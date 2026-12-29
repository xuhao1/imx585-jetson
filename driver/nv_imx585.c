// SPDX-License-Identifier: GPL-2.0-only
/* Sony IMX585 for Jetson, V4L2 and Argus through tegracam. Jetson Linux R39.2.1
 * Copyright (c) 2026 Hao Xu */
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_graph.h>
#include <linux/regmap.h>
#include <linux/workqueue.h>
#include <media/tegra_v4l2_camera.h>
#include <media/tegracam_core.h>
#include <media/mc_common.h>
#include "imx585_tables.h"
#include "timing.h"

struct mode {
	u16 width, height, left, top;
	u8 bits, rate_sel, bin;
	u16 hmax, min_vmax;
	u32 max_rate;
};
#include "modes.h"

/* The sensor cannot tell how many lanes are wired. The device tree says so and
 * selects the matching line timing. */
struct variant {
	u32 lanes, tag;
	const struct mode *modes;
	const struct camera_common_frmfmt *formats;
	const u16 *quiet;
	unsigned int count;
};

static const struct variant variants[] = {
	{ 4, IMX585_MODE_SET, modes, formats, quiet_hmax, ARRAY_SIZE(modes) },
	{ 2, IMX585_MODE_SET_2LANE, modes_2lane, formats_2lane, quiet_hmax_2lane,
	  ARRAY_SIZE(modes_2lane) },
};

#define WINMODE 0x3018
#define PIX_HST 0x303c
#define PIX_HWIDTH 0x303e
#define PIX_VST 0x3044
#define PIX_VWIDTH 0x3046

struct imx585 {
	struct tegracam_device tc;
	struct clk *inck;
	struct gpio_desc *reset;
	struct mutex lock;
	const struct v4l2_subdev_ops *common_ops;
	struct v4l2_subdev_ops sd_ops;
	struct v4l2_subdev_pad_ops pad_ops;
	const struct variant *variant;
	struct camera_common_sensor_ops sensor_ops;
	const struct mode *active;
	u32 hmax, vmax, exposure, gain;
	bool held, streaming;
	/* Conversion gain and the write that follows one frame later */
	bool hcg, hcg_pending;
	ktime_t hcg_due;
	struct work_struct hcg_work;
};

static bool auto_hcg = true;
module_param(auto_hcg, bool, 0644);
MODULE_PARM_DESC(auto_hcg, "Use compensated high conversion gain from 25.5 dB in SDR");

static bool quiet_line = true;
module_param(quiet_line, bool, 0644);
MODULE_PARM_DESC(quiet_line, "Use the line period with the least row stripes when the frame rate allows");

static unsigned int pattern;
module_param(pattern, uint, 0644);
MODULE_PARM_DESC(pattern, "Next stream: 0=scene 1=black 2=white 3=555 4=AAA 5=horizontal 6=vertical");

static const struct regmap_config map_config = {
	.reg_bits = 16,
	.val_bits = 8,
	.cache_type = REGCACHE_NONE,
};

static int read8(struct camera_common_data *s, u16 addr, u8 *val)
{
	unsigned int v;
	int ret = regmap_read(s->regmap, addr, &v);

	if (!ret)
		*val = v;
	return ret;
}

static int write8(struct camera_common_data *s, u16 addr, u8 val)
{
	return regmap_write(s->regmap, addr, val);
}

/* Sony values are little endian, register addresses big endian. Stop a
 * sequence on its first error. A REGHOLD release is always attempted. */
static void put(struct imx585 *p, u16 reg, u32 value, size_t len, int *ret)
{
	u8 bytes[3] = { value, value >> 8, value >> 16 };

	if (*ret)
		return;
	*ret = regmap_bulk_write(p->tc.s_data->regmap, reg, bytes, len);
	if (*ret)
		dev_err_ratelimited(p->tc.dev, "write %04x failed: %d\n", reg, *ret);
}

static void check(struct imx585 *p, u16 reg, u32 expected, size_t len, int *ret)
{
	u8 b[3] = {};
	u32 value;

	if (*ret)
		return;
	*ret = regmap_bulk_read(p->tc.s_data->regmap, reg, b, len);
	if (*ret)
		return;
	value = b[0] | (b[1] << 8) | (b[2] << 16);
	if (value != expected) {
		dev_err(p->tc.dev, "%04x read %x expected %x\n", reg, value, expected);
		*ret = -EIO;
	}
}

/* Measured 5.82x (+15.3 dB). HCG needs at least 34 analogue steps. Subtract
 * 51 steps to keep total gain continuous. */
#define HCG_STEPS 51
#define HCG_MIN (34 + HCG_STEPS)

static bool wants_hcg(const struct imx585 *p)
{
	return READ_ONCE(auto_hcg) && p->gain >= HCG_MIN;
}

/* The sensor applies FDG_SEL0 one frame before a gain written in the same
 * group. Both together give one frame that is 5.8x too bright or too dark.
 * Write the gain now and FDG_SEL0 one frame after the gain was released. */
static void arm_hcg(struct imx585 *p)
{
	p->hcg_due = ktime_add_ns(ktime_get(), div_u64((u64)p->hmax * p->vmax *
						       NSEC_PER_SEC, TIMEBASE));
	queue_work(system_highpri_wq, &p->hcg_work);
}

static int apply_gain(struct imx585 *p)
{
	bool own = !p->held;
	int ret = 0, release;

	if (!p->streaming) {
		p->hcg = wants_hcg(p);
		put(p, IMX585_REG_FDG_SEL0, p->hcg, 1, &ret);
	} else if (!p->hcg_pending && wants_hcg(p) != p->hcg) {
		p->hcg = !p->hcg;
		p->hcg_pending = true;
	}
	/* While a switch is pending the gain follows its target. The work
	 * applies the latest request again if that needs the other one. */
	if (own)
		put(p, IMX585_REG_REGHOLD, 1, 1, &ret);
	put(p, IMX585_REG_ANALOG_GAIN_LSB,
	    p->hcg ? max_t(u32, p->gain, HCG_MIN) - HCG_STEPS : p->gain, 2, &ret);
	if (own) {
		release = write8(p->tc.s_data, IMX585_REG_REGHOLD, 0);
		if (!ret)
			ret = release;
		if (p->hcg_pending)
			arm_hcg(p);
	}
	return ret;
}

static void hcg_work(struct work_struct *work)
{
	struct imx585 *p = container_of(work, struct imx585, hcg_work);
	s64 wait = ktime_us_delta(p->hcg_due, ktime_get());
	int ret = 0;

	if (wait > 0)
		usleep_range(wait, wait + 50);
	mutex_lock(&p->lock);
	if (p->streaming && p->hcg_pending) {
		put(p, IMX585_REG_FDG_SEL0, p->hcg, 1, &ret);
		p->hcg_pending = false;
		if (wants_hcg(p) != p->hcg)
			apply_gain(p);
	}
	mutex_unlock(&p->lock);
}

static int set_hold(struct tegracam_device *tc, bool hold)
{
	struct imx585 *p = tc->priv;
	int ret;

	mutex_lock(&p->lock);
	ret = write8(tc->s_data, IMX585_REG_REGHOLD, hold);
	if (!ret) {
		p->held = hold;
		if (!hold && p->streaming && p->hcg_pending)
			arm_hcg(p);
	}
	mutex_unlock(&p->lock);
	return ret;
}

static int set_gain(struct tegracam_device *tc, s64 gain)
{
	struct imx585 *p = tc->priv;
	int ret = 0;

	mutex_lock(&p->lock);
	p->gain = clamp_t(s64, gain, 0, 720) / 3;
	if (p->active)
		ret = apply_gain(p);
	mutex_unlock(&p->lock);
	return ret;
}

static u32 pick_hmax(const struct imx585 *p, const struct mode *m, u32 microfps)
{
	u32 quiet = p->variant->quiet[m - p->variant->modes];

	return line_period(m->hmax, READ_ONCE(quiet_line) ? quiet : 0,
			   m->min_vmax, microfps);
}

/* The shutter is relative to the frame end. Commit both in the same
 * frame even when the application does not issue a group hold. */
static int apply_timing(struct imx585 *p, u32 hmax, u32 vmax, u32 exposure)
{
	int ret = 0, release;
	bool own = !p->held;
	u32 shr = shutter(hmax, vmax, exposure);

	if (own)
		put(p, IMX585_REG_REGHOLD, 1, 1, &ret);
	if (p->hmax != hmax)
		put(p, IMX585_REG_HMAX_LSB, hmax, 2, &ret);
	if (p->vmax != vmax)
		put(p, IMX585_REG_VMAX_LSB, vmax, 3, &ret);
	put(p, IMX585_REG_SHR_LSB, shr, 3, &ret);
	if (own) {
		release = write8(p->tc.s_data, IMX585_REG_REGHOLD, 0);
		if (!ret)
			ret = release;
	}
	if (!ret) {
		p->hmax = hmax;
		p->vmax = vmax;
		p->exposure = exposure;
	}
	return ret;
}

static int set_rate(struct tegracam_device *tc, s64 microfps)
{
	struct imx585 *p = tc->priv;
	const struct mode *m;
	u32 hmax;
	int ret = 0;

	mutex_lock(&p->lock);
	m = p->active;
	if (m) {
		if (microfps < 1000000 || microfps > m->max_rate) {
			ret = -ERANGE;
		} else {
			hmax = pick_hmax(p, m, microfps);
			ret = apply_timing(p, hmax, frame_lines(hmax, m->min_vmax, microfps),
					   p->exposure);
		}
	}
	mutex_unlock(&p->lock);
	return ret;
}

static int set_exposure(struct tegracam_device *tc, s64 us)
{
	struct imx585 *p = tc->priv;
	int ret = 0;

	mutex_lock(&p->lock);
	if (p->active)
		ret = apply_timing(p, p->hmax, p->vmax, clamp_t(s64, us, 1, 999000));
	mutex_unlock(&p->lock);
	return ret;
}

static const u32 controls[] = {
	TEGRA_CAMERA_CID_GAIN, TEGRA_CAMERA_CID_EXPOSURE,
	TEGRA_CAMERA_CID_FRAME_RATE, TEGRA_CAMERA_CID_SENSOR_MODE_ID,
};

static struct tegracam_ctrl_ops ctrl_ops = {
	.numctrls = ARRAY_SIZE(controls),
	.ctrl_cid_list = controls,
	.set_gain = set_gain,
	.set_exposure = set_exposure,
	.set_frame_rate = set_rate,
	.set_group_hold = set_hold,
};

/* Use a private clock handle. R39 camera_common_s_power enables its
 * optional mclk AFTER power_on(), too late for this module's XCLR. */
static int power_on(struct camera_common_data *s)
{
	struct imx585 *p = s->priv;
	int ret;

	if (s->power->state == SWITCH_ON)
		return 0;
	ret = clk_set_rate(p->inck, 24000000);
	if (ret)
		return ret;
	if (clk_get_rate(p->inck) != 24000000)
		return -ERANGE;
	ret = clk_prepare_enable(p->inck);
	if (ret)
		return ret;
	usleep_range(500, 800);
	gpiod_set_value_cansleep(p->reset, 0);
	usleep_range(12000, 14000);
	s->power->state = SWITCH_ON;
	return 0;
}

static void end_stream(struct imx585 *p)
{
	mutex_lock(&p->lock);
	p->streaming = false;
	p->hcg_pending = false;
	mutex_unlock(&p->lock);
	cancel_work_sync(&p->hcg_work);
}

static int power_off(struct camera_common_data *s)
{
	struct imx585 *p = s->priv;

	end_stream(p);
	mutex_lock(&p->lock);
	if (s->power->state == SWITCH_ON) {
		gpiod_set_value_cansleep(p->reset, 1);
		usleep_range(100, 200);
		clk_disable_unprepare(p->inck);
		s->power->state = SWITCH_OFF;
	}
	p->active = NULL;
	p->held = false;
	mutex_unlock(&p->lock);
	return 0;
}

static struct camera_common_pdata *parse_dt(struct tegracam_device *tc)
{
	return devm_kzalloc(tc->dev, sizeof(struct camera_common_pdata), GFP_KERNEL);
}

static int power_get(struct tegracam_device *tc)
{
	tc->s_data->power->state = SWITCH_OFF;
	return 0;
}

static int power_put(struct tegracam_device *tc)
{
	return power_off(tc->s_data);
}

static int program_mode(struct imx585 *p, const struct mode *m)
{
	struct camera_common_data *s = p->tc.s_data;
	const struct reg_8 *adc;
	bool crop = m->left || m->top;
	u32 hmax = pick_hmax(p, m, 30000000);
	int ret;

	adc = m->bin ? imx585_mode_1928x1090_12bit :
		(m->bits == 10 ? imx585_mode_3856x2180_10bit :
				 imx585_mode_3856x2180_12bit);
	p->active = NULL;
	p->gain = 0;
	p->hcg = false;
	ret = write8(s, IMX585_REG_REGHOLD, 0);
	if (ret)
		return ret;
	p->held = false;
	ret = regmap_util_write_table_8(s->regmap, imx585_mode_common, NULL, 0,
				       IMX585_TABLE_WAIT_MS, IMX585_TABLE_END);
	if (!ret)
		ret = regmap_util_write_table_8(s->regmap, adc, NULL, 0,
					       IMX585_TABLE_WAIT_MS, IMX585_TABLE_END);
	put(p, IMX585_REG_LANEMODE, p->variant->lanes - 1, 1, &ret);
	put(p, IMX585_REG_DATARATE_SEL, m->rate_sel, 1, &ret);
	put(p, IMX585_REG_HMAX_LSB, m->hmax, 2, &ret);
	put(p, WINMODE, crop ? 0x14 : 0x10, 1, &ret);
	if (crop) {
		put(p, PIX_HST, m->left, 2, &ret);
		put(p, PIX_HWIDTH, m->width, 2, &ret);
		put(p, PIX_VST, m->top, 2, &ret);
		put(p, PIX_VWIDTH, m->height, 2, &ret);
	}
	put(p, IMX585_REG_ANALOG_GAIN_LSB, 0, 2, &ret);
	check(p, IMX585_REG_INCK_SEL, 4, 1, &ret);
	check(p, IMX585_REG_DATARATE_SEL, m->rate_sel, 1, &ret);
	check(p, IMX585_REG_HMAX_LSB, m->hmax, 2, &ret);
	check(p, IMX585_REG_LANEMODE, p->variant->lanes - 1, 1, &ret);
	if (ret)
		return ret;
	p->active = m;
	p->hmax = m->hmax;
	p->vmax = 0;
	ret = apply_timing(p, hmax, frame_lines(hmax, m->min_vmax, 30000000), 5000);
	if (ret)
		p->active = NULL;
	return ret;
}

static int set_mode(struct tegracam_device *tc)
{
	struct imx585 *p = tc->priv;
	struct camera_common_data *s = tc->s_data;
	const struct mode *m;
	int ret;

	if ((unsigned int)s->mode >= p->variant->count || s->numlanes != p->variant->lanes)
		return -EINVAL;
	m = &p->variant->modes[s->mode];
	if (s->fmt_width != m->width || s->fmt_height != m->height ||
	    s->colorfmt->code != (m->bits == 10 ? MEDIA_BUS_FMT_SRGGB10_1X10 :
						  MEDIA_BUS_FMT_SRGGB12_1X12))
		return dev_err_probe(tc->dev, -EINVAL, "mode %d requires %ux%u RG%u\n",
				     s->mode, m->width, m->height, m->bits);
	mutex_lock(&p->lock);
	ret = program_mode(p, m);
	mutex_unlock(&p->lock);
	return ret;
}

/* preferred_stride can also be changed after the format. Only warn, a failed start
 * leaves the R39.2.1 VI channel half enabled. */
static void check_stride(struct tegracam_device *tc)
{
	struct tegra_channel *chan = v4l2_get_subdev_hostdata(&tc->s_data->subdev);

	if (chan && !chan->bypass && !IS_ALIGNED(chan->format.bytesperline, 64))
		dev_warn(tc->dev, "stride %u is not a multiple of 64, odd rows are shifted. Set the format after preferred_stride\n",
			 chan->format.bytesperline);
}

static int start(struct tegracam_device *tc)
{
	static const u8 patterns[] = { 0, 0, 1, 2, 3, 0x0a, 0x0b };
	unsigned int pat = READ_ONCE(pattern);
	struct imx585 *p = tc->priv;
	int ret = 0;

	if (pat >= ARRAY_SIZE(patterns))
		return -EINVAL;
	check_stride(tc);
	mutex_lock(&p->lock);
	if (!p->active || p->held) {
		ret = -EINVAL;
		goto out;
	}
	check(p, IMX585_REG_VMAX_LSB, p->vmax, 3, &ret);
	check(p, IMX585_REG_HMAX_LSB, p->hmax, 2, &ret);
	check(p, IMX585_REG_SHR_LSB, shutter(p->hmax, p->vmax, p->exposure), 3, &ret);
	put(p, IMX585_REG_BLKLEVEL_LSB, pat ? 0 : 50, 2, &ret);
	put(p, IMX585_REG_TPG_PATSEL, patterns[pat], 1, &ret);
	put(p, IMX585_REG_TPG_EN_DUOUT, !!pat, 1, &ret);
	put(p, IMX585_REG_TPG_TESTCLKEN, pat ? 0x0a : 0x02, 1, &ret);
	put(p, IMX585_REG_STANDBY, IMX585_MODE_STREAMING, 1, &ret);
	if (!ret) {
		usleep_range(30000, 32000);
		put(p, IMX585_REG_XMSTA, 0, 1, &ret);
		p->streaming = !ret;
		if (ret)
			write8(tc->s_data, IMX585_REG_STANDBY, IMX585_MODE_STANDBY);
	}
out:
	mutex_unlock(&p->lock);
	return ret;
}

static int stop(struct tegracam_device *tc)
{
	struct imx585 *p = tc->priv;
	int ret, standby;

	end_stream(p);
	mutex_lock(&p->lock);
	ret = write8(tc->s_data, IMX585_REG_XMSTA, 1);
	usleep_range(30000, 32000);
	standby = write8(tc->s_data, IMX585_REG_STANDBY, IMX585_MODE_STANDBY);
	p->active = NULL;
	mutex_unlock(&p->lock);
	return ret ?: standby;
}

static const struct camera_common_sensor_ops sensor_ops = {
	.power_on = power_on,
	.power_off = power_off,
	.read_reg = read8,
	.write_reg = write8,
	.parse_dt = parse_dt,
	.power_get = power_get,
	.power_put = power_put,
	.set_mode = set_mode,
	.start_streaming = start,
	.stop_streaming = stop,
};

/*
 * R39.2.1 tegra_channel_fmts_bitmap_init() attaches hostdata and then
 * enumerates pad codes before registering the video node. Set this VI
 * channel's native stride alignment at that point. A 7712-byte stride
 * at 3856 pixels shifts alternate rows by 16 samples on VI5.
 *
 * The published NVIDIA channel layout is specific to this BSP. Never
 * change shared tegracam ops, the VI module or another sensor's channel.
 */
static int enum_code(struct v4l2_subdev *sd, struct v4l2_subdev_state *state,
		     struct v4l2_subdev_mbus_code_enum *code)
{
	struct imx585 *p = to_camera_common_data(sd->dev)->priv;
	struct tegra_channel *chan = v4l2_get_subdev_hostdata(sd);

	if (chan && code->index == 0 && chan->subdev_on_csi == sd &&
	    chan->numlanes == p->variant->lanes && chan->stride_align == TEGRA_STRIDE_ALIGNMENT &&
	    chan->width_align == TEGRA_WIDTH_ALIGNMENT &&
	    chan->height_align == TEGRA_HEIGHT_ALIGNMENT) {
		chan->stride_align = 64;
		dev_info(sd->dev, "VI pitch alignment set to 64 bytes\n");
	}
	return p->common_ops->pad->enum_mbus_code(sd, state, code);
}

/*
 * The VI core rounds a requested stride first and then raises it to the bare
 * width * 2. A preferred_stride left over from a narrower mode thus ends up as
 * an unaligned 7712 at full width. Drop it, zero selects the aligned default.
 * The VI calls set_fmt before it computes the stride.
 */
static int set_fmt(struct v4l2_subdev *sd, struct v4l2_subdev_state *state,
		   struct v4l2_subdev_format *fmt)
{
	struct imx585 *p = to_camera_common_data(sd->dev)->priv;
	struct tegra_channel *chan = v4l2_get_subdev_hostdata(sd);
	int ret = p->common_ops->pad->set_fmt(sd, state, fmt);

	if (!ret && chan && chan->subdev_on_csi == sd &&
	    chan->preferred_stride < fmt->format.width * 2)
		chan->preferred_stride = 0;
	return ret;
}

static int registered(struct v4l2_subdev *sd)
{
	struct imx585 *p = to_camera_common_data(sd->dev)->priv;

	if (sd->ops == &p->sd_ops)
		return 0;
	p->common_ops = sd->ops;
	p->sd_ops = *sd->ops;
	p->pad_ops = *sd->ops->pad;
	p->pad_ops.enum_mbus_code = enum_code;
	p->pad_ops.set_fmt = set_fmt;
	p->sd_ops.pad = &p->pad_ops;
	sd->ops = &p->sd_ops;
	return 0;
}

static const struct v4l2_subdev_internal_ops internal_ops = {
	.registered = registered,
};

static const struct variant *find_variant(struct device *dev)
{
	struct device_node *ep = of_graph_get_next_endpoint(dev->of_node, NULL);
	u32 lanes = 0, tag = 0;
	unsigned int i;

	of_property_read_u32(ep, "bus-width", &lanes);
	of_node_put(ep);
	of_property_read_u32(dev->of_node, "soar,mode-set", &tag);
	for (i = 0; i < ARRAY_SIZE(variants); i++)
		if (variants[i].lanes == lanes && variants[i].tag == tag)
			return &variants[i];
	dev_err(dev, "no timing for %u lanes with DTBO mode set %08x\n", lanes, tag);
	return NULL;
}

static int imx585_probe(struct i2c_client *client)
{
	const struct variant *variant;
	struct device *dev = &client->dev;
	struct tegracam_device *tc;
	struct imx585 *p;
	int ret;

	variant = find_variant(dev);
	if (!variant)
		return -EINVAL;
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;
	mutex_init(&p->lock);
	INIT_WORK(&p->hcg_work, hcg_work);
	p->variant = variant;
	p->sensor_ops = sensor_ops;
	p->sensor_ops.numfrmfmts = variant->count;
	p->sensor_ops.frmfmt_table = variant->formats;
	p->reset = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(p->reset))
		return dev_err_probe(dev, PTR_ERR(p->reset), "reset GPIO\n");
	/* EXTPERIPH1 on CIS0, EXTPERIPH2 on CIS1 */
	p->inck = devm_clk_get(dev, NULL);
	if (IS_ERR(p->inck))
		return dev_err_probe(dev, PTR_ERR(p->inck), "master clock\n");
	tc = &p->tc;
	tc->client = client;
	tc->dev = dev;
	strscpy(tc->name, "imx585", sizeof(tc->name));
	tc->dev_regmap_config = &map_config;
	tc->sensor_ops = &p->sensor_ops;
	tc->v4l2sd_internal_ops = &internal_ops;
	tc->tcctrl_ops = &ctrl_ops;
	ret = tegracam_device_register(tc);
	if (ret)
		return ret;
	tegracam_set_privdata(tc, p);
	if (tc->s_data->sensor_props.num_modes != variant->count) {
		ret = -EINVAL;
		goto fail;
	}
	ret = power_on(tc->s_data);
	if (ret)
		goto fail;
	/* No unique chip ID. Match observed standby, native width and height
	 * defaults before the first configuration write. */
	check(p, IMX585_REG_STANDBY, 1, 1, &ret);
	check(p, PIX_HWIDTH, 3856, 2, &ret);
	check(p, PIX_VWIDTH, 2180, 2, &ret);
	power_off(tc->s_data);
	if (ret)
		goto fail;
	ret = tegracam_v4l2subdev_register(tc, true);
	if (!ret) {
		dev_info(dev, "IMX585 24 MHz, %u lanes, %u modes\n", variant->lanes, variant->count);
		return 0;
	}
fail:
	tegracam_device_unregister(tc);
	return dev_err_probe(dev, ret, "IMX585 setup failed\n");
}

static void imx585_remove(struct i2c_client *client)
{
	struct camera_common_data *s = to_camera_common_data(&client->dev);
	struct imx585 *p = s->priv;

	tegracam_v4l2subdev_unregister(&p->tc);
	tegracam_device_unregister(&p->tc);
}

static const struct of_device_id matches[] = {
	{ .compatible = "wanshi,imx585" },
	{}
};
MODULE_DEVICE_TABLE(of, matches);

static const struct i2c_device_id ids[] = { { "imx585", 0 }, {} };
MODULE_DEVICE_TABLE(i2c, ids);

static struct i2c_driver imx585_driver = {
	.driver = { .name = "imx585", .of_match_table = matches },
	.probe = imx585_probe,
	.remove = imx585_remove,
	.id_table = ids,
};
module_i2c_driver(imx585_driver);

MODULE_DESCRIPTION("Wanshi IMX585 for DM-ORIN NX");
MODULE_LICENSE("GPL v2");
