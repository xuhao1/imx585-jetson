/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef IMX585_TIMING_H
#define IMX585_TIMING_H

/* HMAX counts ticks of the sensor's internal 74.25 MHz timebase. The
 * transport pixel rate and rounded DT line_length are not this clock. */
#define TIMEBASE 74250000ULL

static inline unsigned int frame_lines(unsigned int hmax, unsigned int min_vmax,
				       unsigned int microfps)
{
	unsigned long long d, pairs;

	if (!hmax || !microfps)
		return 0;
	d = 2ULL * hmax * microfps;
	pairs = (TIMEBASE * 1000000 + d / 2) / d;
	if (pairs * 2 < min_vmax)
		return min_vmax;
	if (pairs > 0x7ffff)
		return 0xffffe;
	return pairs * 2;
}

/* Rows are sampled in pairs, so a periodic interference aliases into row
 * stripes whose strength depends on the line period. Take the quiet period
 * when the requested rate still fits, otherwise the shortest line. */
static inline unsigned int line_period(unsigned int fast, unsigned int quiet,
				       unsigned int min_vmax,
				       unsigned int microfps)
{
	if (quiet > fast && (unsigned long long)quiet * min_vmax * microfps <=
			    TIMEBASE * 1000000)
		return quiet;
	return fast;
}

static inline unsigned int shutter(unsigned int hmax, unsigned int vmax,
				   unsigned int exposure_us)
{
	unsigned long long d = 2000000ULL * hmax;
	unsigned long long pairs = (TIMEBASE * exposure_us + d / 2) / d;

	if (pairs < 1)
		return vmax - 2;
	if (pairs * 2 >= vmax - 8)
		return 8;
	return vmax - pairs * 2;
}

#endif
