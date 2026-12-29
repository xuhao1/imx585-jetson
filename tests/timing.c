// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include "timing.h"

int main(void)
{
	assert(frame_lines(550, 2250, 60000000) == 2250);
	assert(frame_lines(550, 2250, 30000000) == 4500);
	assert(frame_lines(660, 2250, 50000000) == 2250);
	assert(frame_lines(366, 2250, 90163934) == 2250);
	assert(frame_lines(366, 1150, 176407697) == 1150);
	assert(frame_lines(366, 310, 654415653) == 310);
	assert(frame_lines(366, 310, 1) == 0xffffe);
	assert(frame_lines(550, 2250, 0) == 0);
	/* Quiet line only while the requested rate still fits. */
	assert(line_period(366, 468, 2250, 30000000) == 468);
	assert(line_period(366, 468, 2250, 70512820) == 468);
	assert(line_period(366, 468, 2250, 70512821) == 366);
	assert(line_period(366, 468, 2250, 90163934) == 366);
	assert(line_period(550, 0, 2250, 30000000) == 550);
	assert(shutter(550, 2250, 10000) == 900);
	assert(shutter(550, 2250, 999000) == 8);
	assert(shutter(550, 2250, 0) == 2248);
	for (unsigned h = 366; h <= 1100; h += 2) {
		unsigned last = 0xffffe;
		for (unsigned r = 1000000; r <= 655000000; r += 279991) {
			unsigned v = frame_lines(h, 310, r);
			assert(v >= 310 && v <= last && !(v & 1));
			last = v;
			unsigned s = shutter(h, v, 3119);
			assert(s >= 8 && s <= v-2 && !(s & 1));
		}
	}
	puts("Timing tests passed");
}
