// SPDX-License-Identifier: GPL-2.0-only
/* Single-fd Tegra V4L2 capture. Do not do file I/O in the timed loop. */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

enum { NB = 8, TEGRA = V4L2_CTRL_CLASS_CAMERA + 0x2000 };
struct sample {
	uint32_t seq, bytes, flags;
	int64_t ts_us, dq_us;
};

static int64_t now_us(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

static void fail(const char *what)
{
	perror(what);
	exit(1);
}

static void call(int fd, unsigned long req, void *arg, const char *name)
{
	int rc;
	do {
		rc = ioctl(fd, req, arg);
	} while (rc < 0 && errno == EINTR);
	if (rc < 0)
		fail(name);
}
#define IO(request, arg) call(fd, request, arg, #request)

static unsigned number(const char *text)
{
	char *end;
	unsigned long n = strtoul(text, &end, 10);
	if (!*text || *end || n > INT32_MAX) {
		fprintf(stderr, "Invalid argument %s\n", text);
		exit(1);
	}
	return n;
}

static void ctrl(int fd, unsigned id, unsigned value)
{
	struct v4l2_ext_control c = { .id = TEGRA + id, .value64 = value };
	struct v4l2_ext_controls cs = { .which = V4L2_CTRL_WHICH_CUR_VAL,
					.count = 1, .controls = &c };
	IO(VIDIOC_S_EXT_CTRLS, &cs);
	IO(VIDIOC_G_EXT_CTRLS, &cs);
	if (c.value64 != value) {
		fprintf(stderr, "Control %#x clamped %u -> %lld\n", c.id, value, c.value64);
		exit(1);
	}
}

int main(int argc, char **argv)
{
	if (argc != 10 && argc != 11) {
		fprintf(stderr, "capture DEVICE MODE W H BITS MICROFPS US GAIN N [RAW]\n");
		return 1;
	}
	const int64_t t0 = now_us();
	int fd = open(argv[1], O_RDWR | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0)
		fail(argv[1]);
	struct v4l2_capability cap = {0};
	IO(VIDIOC_QUERYCAP, &cap);
	if (!strstr((char *)cap.card, "imx585")) {
		fprintf(stderr, "Unexpected camera %s\n", cap.card);
		return 1;
	}
	unsigned mode = number(argv[2]), w = number(argv[3]), h = number(argv[4]);
	unsigned bits = number(argv[5]), rate = number(argv[6]), us = number(argv[7]);
	unsigned gain = number(argv[8]), n = number(argv[9]);
	if (w > 3856 || h > 2180 || !w || !h || (bits != 10 && bits != 12) ||
	    rate < 1000000 || !n || n > 2000000)
		return 1;
	unsigned stride = (w * 2 + 63) & ~63U;
	unsigned pix = bits == 10 ? V4L2_PIX_FMT_SRGGB10 : V4L2_PIX_FMT_SRGGB12;
	enum v4l2_buf_type type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	struct v4l2_format fmt = { .type = type };
	struct v4l2_pix_format *f = &fmt.fmt.pix;
	struct v4l2_requestbuffers req = { .type = type, .count = NB,
					   .memory = V4L2_MEMORY_MMAP };
	struct sample *samples = calloc(n, sizeof(*samples));
	if (!samples)
		fail("calloc");
	ctrl(fd, 100, 0);  /* bypass_mode */
	ctrl(fd, 101, 1);  /* override_enable */
	ctrl(fd, 8, mode);
	ctrl(fd, 110, stride);
	f->width = w;
	f->height = h;
	f->pixelformat = pix;
	f->field = V4L2_FIELD_NONE;
	f->bytesperline = stride;
	IO(VIDIOC_S_FMT, &fmt);
	if (f->width != w || f->height != h || f->pixelformat != pix ||
	    f->bytesperline != stride || f->sizeimage < stride*h) {
		fprintf(stderr, "Format changed to %ux%u %#x stride %u size %u\n",
			f->width, f->height, f->pixelformat, f->bytesperline, f->sizeimage);
		return 1;
	}
	ctrl(fd, 11, rate);
	ctrl(fd, 10, us);
	ctrl(fd, 9, gain);
	IO(VIDIOC_REQBUFS, &req);
	if (req.count < 3 || req.count > NB)
		return 1;
	void *mem[NB];
	unsigned lens[NB];
	struct v4l2_buffer buf = { .type = type, .memory = V4L2_MEMORY_MMAP };
	for (unsigned i = 0; i < req.count; ++i) {
		buf.index = i;
		IO(VIDIOC_QUERYBUF, &buf);
		lens[i] = buf.length;
		mem[i] = mmap(NULL, buf.length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, buf.m.offset);
		if (mem[i] == MAP_FAILED)
			fail("mmap");
		IO(VIDIOC_QBUF, &buf);
	}
	unsigned char *raw = NULL;
	if (argc == 11) {
		raw = malloc(w*h*2);
		if (!raw)
			fail("malloc");
	}
	struct pollfd poller = { .fd = fd, .events = POLLIN };
	IO(VIDIOC_STREAMON, &type);
	unsigned count = 0, errors = 0;
	int saved = 0;
	while (count < n) {
		int ret = poll(&poller, 1, 3500);
		if (ret < 0 && errno == EINTR)
			continue;
		if (ret <= 0 || !(poller.revents & POLLIN)) {
			fprintf(stderr, "Poll failed at buffer %u (result %d)\n", count, ret);
			break;
		}
		if (ioctl(fd, VIDIOC_DQBUF, &buf) < 0) {
			if (errno == EAGAIN || errno == EINTR)
				continue;
			perror("DQBUF");
			break;
		}
		if (buf.index >= req.count || buf.bytesused > lens[buf.index])
			break;
		struct sample *s = &samples[count++];
		s->dq_us = now_us() - t0;
		s->ts_us = buf.timestamp.tv_sec * 1000000LL + buf.timestamp.tv_usec;
		s->seq = buf.sequence;
		s->flags = buf.flags;
		s->bytes = buf.bytesused;
		if ((buf.flags & V4L2_BUF_FLAG_ERROR) || buf.bytesused < stride*h)
			errors++;
		else if (raw && count == n) {
			/* Save only the final frame, after timestamping one's last dequeue.
			 * Strip padding before exporting tightly packed 16-bit samples. */
			for (unsigned row = 0; row < h; ++row)
				memcpy(raw + row*w*2, (char *)mem[buf.index] + row*stride, w*2);
			saved = 1;
		}
		if (count != n)
			IO(VIDIOC_QBUF, &buf);
	}
	IO(VIDIOC_STREAMOFF, &type);
	for (unsigned i = 0; i < req.count; ++i)
		munmap(mem[i], lens[i]);
	close(fd);
	if (saved) {
		FILE *out = fopen(argv[10], "wb");
		if (!out || fwrite(raw, w*2, h, out) != h || fclose(out))
			fail("write raw");
	}
	printf("seq,ts_us,dq_us,bytes,flags\n");
	for (unsigned i = 0; i < count; ++i) {
		const struct sample *s = &samples[i];
		printf("%u,%" PRId64 ",%" PRId64 ",%u,%u\n", s->seq, s->ts_us,
		       s->dq_us, s->bytes, s->flags);
	}
	free(samples);
	free(raw);
	return count != n ? 1 : errors ? 2 : 0;
}
