// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Apply the linker's workaround for Arm Cortex-A53 erratum 843419 to programs
 * and libraries that were linked without it.
 *
 * On a Cortex-A53 up to r0p4 this sequence can load from the wrong address:
 *
 *	adrp	x1, page		at an address ending in 0xff8 or 0xffc
 *	<a load or store that leaves x1 as it is>
 *	<optionally one instruction that is no branch>
 *	ldr	x0, [x1, #offset]	any load or store with an unsigned offset
 *
 * ld and lld avoid it with --fix-cortex-a53-843419, in one of two ways, and so
 * does this program on the finished file:
 *
 *  - ADRP becomes ADR when the page is within 1 MiB: the same address, from an
 *    instruction the erratum does not concern;
 *  - otherwise the last load or store moves out of the sequence, and a branch
 *    there and back takes its place. When the executable segment has unused
 *    zero padding after it before the next segment or section, the moved
 *    instructions go into that padding and the segment grows to cover them,
 *    keeping the program headers (including the build ID note) untouched.
 *    Only when no padding is available are they appended behind the file as a
 *    segment of their own, reusing the notes' program header.
 *
 * Where neither can be done (the end of a very large library is out of a
 * branch's reach, or there are no notes), ADRP and the load or store after it
 * change places, if they have no register in common and nothing branches to
 * the second one.
 *
 * Either way the program does exactly what it did, on every CPU. A file is
 * changed only where the sequence occurs, and running it again changes nothing.
 */
#define _GNU_SOURCE
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/xattr.h>
#include <unistd.h>

#define CAPS "security.capability"
#define ALIGN 0x10000ull	/* the largest page size */

static bool check_only;
static long files_affected, places_found, places_left;
static bool failed;

/* What is appended to the file: the moved instructions, each with its branch back. */
struct moved {
	uint32_t *insns;
	size_t count, room;
	uint64_t offset, address;
};

/* Unused zero padding at the tail of an executable segment, before the next segment or section. */
struct slack {
	uint64_t offset, address, used, room;
};

static bool is_adrp(uint32_t insn)
{
	return (insn & 0x9f000000) == 0x90000000;
}

static bool is_load_store(uint32_t insn)
{
	return (insn & 0x0a000000) == 0x08000000;
}

static bool is_load_store_offset(uint32_t insn, uint32_t base)
{
	return (insn & 0x3b000000) == 0x39000000 && ((insn >> 5) & 31) == base;
}

static bool is_branch(uint32_t insn)
{
	return (insn & 0x1c000000) == 0x14000000;
}

/* A load into the register, so that what follows does not use ADRP's result. */
static bool loads_into(uint32_t insn, uint32_t reg)
{
	if (insn & 1 << 26)					/* floating point and vectors */
		return false;
	if ((insn & 0x3a000000) == 0x28000000)			/* a pair */
		return (insn & 1 << 22) && ((insn & 31) == reg || ((insn >> 10) & 31) == reg);
	if ((insn & 0x3b000000) == 0x39000000 || (insn & 0x3b200000) == 0x38000000)
		return (insn & 3 << 22) && (insn & 0xc0c00000) != 0xc0800000 &&	/* no prefetch */
		       (insn & 31) == reg;
	return false;
}

/* The place of the load or store that can go wrong (2 or 3), or 0. */
static int find_sequence(const uint32_t *insn, size_t count)
{
	uint32_t base = insn[0] & 31;

	if (count < 3 || !is_adrp(insn[0]) || !is_load_store(insn[1]) ||
	    loads_into(insn[1], base))
		return 0;
	if (is_load_store_offset(insn[2], base))
		return 2;
	if (count > 3 && !is_branch(insn[2]) && is_load_store_offset(insn[3], base))
		return 3;
	return 0;
}

/* The distance in ADR (in bytes) and in ADRP (in pages). */
static int64_t get_distance(uint32_t insn)
{
	int64_t distance = ((insn >> 5) & 0x7ffff) << 2 | ((insn >> 29) & 3);

	return distance & (1 << 20) ? distance - (1 << 21) : distance;
}

static uint32_t set_distance(uint32_t insn, int64_t distance)
{
	return (insn & 0x9f00001f) | (uint32_t)(distance & 3) << 29 |
	       (uint32_t)((distance >> 2) & 0x7ffff) << 5;
}

static bool use_adr(uint32_t *insn, uint64_t address)
{
	int64_t distance = get_distance(insn[0]) * 4096 - (int64_t)(address & 4095);
	if (distance < -(1 << 20) || distance >= 1 << 20)
		return false;
	insn[0] = set_distance(insn[0] & 0x7fffffff, distance);
	return true;
}

static uint32_t branch(uint64_t from, uint64_t to)
{
	return 0x14000000 | (uint32_t)(((int64_t)(to - from) >> 2) & 0x3ffffff);
}

/* Where the moved instructions go: behind the file, and behind the program in memory. */
static struct moved behind(const Elf64_Ehdr *elf, const Elf64_Phdr *segments, uint64_t size)
{
	struct moved moved = { .offset = (size + 7) & ~7ull };
	uint64_t end = 0;

	for (int i = 0; i < elf->e_phnum; i++)
		if (segments[i].p_type == PT_LOAD && segments[i].p_vaddr + segments[i].p_memsz > end)
			end = segments[i].p_vaddr + segments[i].p_memsz;
	/* Address and offset agree within a page, whatever the page size. */
	moved.address = ((end + ALIGN - 1) & ~(ALIGN - 1)) + (moved.offset & (ALIGN - 1));
	return moved;
}

static bool move_away(struct moved *moved, uint32_t *insn, uint64_t address)
{
	uint64_t to = moved->address + moved->count * 4;

	if (to + 4 - address >= 128 << 20)
		return false;
	if (moved->count + 2 > moved->room) {
		size_t room = moved->room ? moved->room * 2 : 64;
		uint32_t *insns = realloc(moved->insns, room * 4);

		if (!insns)
			return false;
		moved->insns = insns;
		moved->room = room;
	}
	moved->insns[moved->count++] = *insn;
	moved->insns[moved->count++] = branch(to + 4, address + 4);
	*insn = branch(address, to);
	return true;
}

static struct slack find_slack(const uint8_t *file, uint64_t size, const Elf64_Ehdr *elf,
			       const Elf64_Phdr *segments, int index)
{
	const Elf64_Phdr *code = &segments[index];
	struct slack slack = { 0 };
	uint64_t tail, max_off = size, max_va = UINT64_MAX, avail;

	if (code->p_memsz != code->p_filesz)
		return slack;
	tail = code->p_offset + code->p_filesz;
	slack.offset = (tail + 3) & ~3ull;
	if (slack.offset > size)
		return (struct slack){ 0 };
	slack.address = code->p_vaddr + (slack.offset - code->p_offset);

	for (int i = 0; i < elf->e_phnum; i++) {
		const Elf64_Phdr *seg = &segments[i];

		if (i == index)
			continue;
		if (seg->p_filesz) {
			if (seg->p_offset >= tail && seg->p_offset < max_off)
				max_off = seg->p_offset;
			else if (seg->p_offset < tail && seg->p_filesz > slack.offset - seg->p_offset)
				return (struct slack){ 0 };
		}
		if (seg->p_type == PT_LOAD && seg->p_vaddr > code->p_vaddr) {
			/* Stay out of any page the next load segment can map, up to ALIGN. */
			uint64_t next_page = seg->p_vaddr & ~(ALIGN - 1);

			if (next_page < max_va)
				max_va = next_page;
		}
	}
	if (elf->e_shoff && elf->e_shnum && elf->e_shentsize == sizeof(Elf64_Shdr) &&
	    elf->e_shoff <= size &&
	    (uint64_t)elf->e_shnum * sizeof(Elf64_Shdr) <= size - elf->e_shoff &&
	    !(elf->e_shoff & 7)) {
		const Elf64_Shdr *sections = (const void *)(file + elf->e_shoff);

		if (elf->e_shoff >= tail && elf->e_shoff < max_off)
			max_off = elf->e_shoff;
		for (int i = 0; i < elf->e_shnum; i++) {
			const Elf64_Shdr *sec = &sections[i];

			if (sec->sh_type == SHT_NOBITS || !sec->sh_size)
				continue;
			if (sec->sh_offset >= tail && sec->sh_offset < max_off)
				max_off = sec->sh_offset;
			else if (sec->sh_offset < tail && sec->sh_size > slack.offset - sec->sh_offset)
				return (struct slack){ 0 };
		}
	}
	avail = max_off > slack.offset ? max_off - slack.offset : 0;
	if (max_va != UINT64_MAX) {
		uint64_t va_avail = max_va > slack.address ? max_va - slack.address : 0;

		if (va_avail < avail)
			avail = va_avail;
	}
	avail &= ~7ull;
	while (slack.room + 8 <= avail) {
		const uint8_t *p = file + slack.offset + slack.room;

		if (p[0] | p[1] | p[2] | p[3] | p[4] | p[5] | p[6] | p[7])
			break;
		slack.room += 8;
	}
	return slack;
}

static bool move_to_slack(uint8_t *file, struct slack *slack, uint32_t *insn, uint64_t address)
{
	uint64_t to = slack->address + slack->used;
	int64_t dist = (int64_t)(to - address);
	uint32_t pair[2];

	if (slack->used + 8 > slack->room || dist <= -(128ll << 20) || dist >= (128ll << 20))
		return false;
	pair[0] = *insn;
	pair[1] = branch(to + 4, address + 4);
	memcpy(file + slack->offset + slack->used, pair, sizeof(pair));
	*insn = branch(address, to);
	slack->used += 8;
	return true;
}

static int find_notes(const Elf64_Ehdr *elf, const Elf64_Phdr *segments)
{
	for (int i = elf->e_phnum - 1; i >= 0; i--)
		if (segments[i].p_type == PT_NOTE)
			return i;
	return -1;
}

/* The notes' program header becomes the new segment's, the last one to load. */
static void add_segment(const Elf64_Ehdr *elf, Elf64_Phdr *segments, const struct moved *moved)
{
	int notes = find_notes(elf, segments), last = 0;

	for (int i = 0; i < elf->e_phnum; i++)
		if (segments[i].p_type == PT_LOAD)
			last = i;
	for (; notes < last; notes++)
		segments[notes] = segments[notes + 1];
	segments[notes] = (Elf64_Phdr){
		.p_type = PT_LOAD, .p_flags = PF_R | PF_X, .p_offset = moved->offset,
		.p_vaddr = moved->address, .p_paddr = moved->address,
		.p_filesz = moved->count * 4, .p_memsz = moved->count * 4, .p_align = ALIGN,
	};
}

/* Neither uses a register of the other's, nor depends on where it is. */
static bool can_swap(const uint32_t *insn)
{
	uint32_t base = insn[0] & 31, other = insn[1];

	if ((other & 0x3b000000) == 0x18000000 ||	/* relative to itself */
	    (other & 31) == base || ((other >> 5) & 31) == base)
		return false;
	if ((other & 0x3b000000) == 0x39000000 ||	/* an offset, no third register */
	    (other & 0x3b200000) == 0x38000000)
		return true;
	return ((other >> 10) & 31) != base && ((other >> 16) & 31) != base;
}

/* Where a branch at an address goes to, or 0 for any other instruction. */
static uint64_t branch_target(uint32_t insn, uint64_t address)
{
	int64_t distance;

	if ((insn & 0x7c000000) == 0x14000000)		/* B, BL */
		distance = (int32_t)(insn << 6) >> 6;
	else if ((insn & 0xff000000) == 0x54000000 ||	/* B.cond, CBZ, CBNZ */
		 (insn & 0x7e000000) == 0x34000000)
		distance = (int32_t)(insn << 8) >> 13;
	else if ((insn & 0x7e000000) == 0x36000000)	/* TBZ, TBNZ */
		distance = (int32_t)(insn << 13) >> 18;
	else
		return 0;
	return address + distance * 4;
}

/* The last resort for the places in a segment that are left: how many remain. */
static long swap(uint8_t *file, const Elf64_Phdr *code, uint64_t *places, long count)
{
	uint32_t *insns = (uint32_t *)(file + code->p_offset);
	uint64_t start = code->p_vaddr, size = code->p_filesz / 4;
	long left = 0;

	for (uint64_t i = 0; i < size; i++) {
		uint64_t to = branch_target(insns[i], start + i * 4);

		if (!to || ((to + 4) & 4095) > 4)
			continue;
		for (long k = 0; k < count; k++)
			if (places[k] + 4 == to)
				places[k] = 0;
	}
	for (long k = 0; k < count; k++) {
		uint64_t i = (places[k] - start) / 4;
		uint32_t first;

		if (!places[k] || !can_swap(insns + i)) {
			left++;
			continue;
		}
		first = insns[i];
		insns[i] = insns[i + 1];
		/* ADRP counts from its own page, which may now be the next. */
		insns[i + 1] = (places[k] & 4095) != 0xffc ? first :
			       set_distance(first, get_distance(first) - 1);
		/* Not if that only moves the sequence, or completes another. */
		if ((((places[k] + 4) & 4095) == 0xffc && find_sequence(insns + i + 1, size - i - 1)) ||
		    ((places[k] & 4095) == 0xffc && i && find_sequence(insns + i - 1, size - i + 1))) {
			insns[i + 1] = insns[i];
			insns[i] = first;
			left++;
		}
	}
	return left;
}

/* Repairs the file in memory: how many places it had, and in *left how many it still has. */
static long repair(uint8_t *file, uint64_t size, struct moved *moved, long *left)
{
	Elf64_Ehdr *elf = (void *)file;
	Elf64_Phdr *segments;
	long found = 0;
	bool notes;

	*left = 0;
	if (size < sizeof(*elf) || memcmp(elf->e_ident, ELFMAG, SELFMAG) ||
	    elf->e_ident[EI_CLASS] != ELFCLASS64 || elf->e_ident[EI_DATA] != ELFDATA2LSB ||
	    elf->e_machine != EM_AARCH64 || (elf->e_type != ET_EXEC && elf->e_type != ET_DYN) ||
	    elf->e_phentsize != sizeof(*segments) || elf->e_phoff > size || elf->e_phoff & 7 ||
	    elf->e_phnum * sizeof(*segments) > size - elf->e_phoff)
		return 0;
	segments = (void *)(file + elf->e_phoff);
	*moved = behind(elf, segments, size);
	notes = find_notes(elf, segments) >= 0;
	for (int i = 0; i < elf->e_phnum; i++) {
		Elf64_Phdr *code = &segments[i];
		uint64_t start = code->p_vaddr, end = start + code->p_filesz;
		struct slack slack;
		uint64_t places[256];
		long count = 0;

		if (code->p_type != PT_LOAD || !(code->p_flags & PF_X) || code->p_offset > size ||
		    code->p_filesz > size - code->p_offset || (code->p_offset ^ start) & 3)
			continue;
		slack = find_slack(file, size, elf, segments, i);
		for (uint64_t page = start & ~4095ull; page < end; page += 4096)
			for (uint64_t at = page + 0xff8; at < page + 4096; at += 4) {
				uint32_t *insn = (uint32_t *)(file + code->p_offset + (at - start));
				int last;

				if (at < start || at + 12 > end)
					continue;
				last = find_sequence(insn, (end - at) / 4);
				if (!last)
					continue;
				found++;
				if (!use_adr(insn, at) &&
				    !move_to_slack(file, &slack, insn + last, at + 4 * last) &&
				    !(notes && move_away(moved, insn + last, at + 4 * last))) {
					if (count < 256)
						places[count++] = at;
					else
						(*left)++;
				}
			}
		if (count)
			*left += swap(file, code, places, count);
		if (slack.used) {
			uint64_t grown = slack.offset + slack.used - code->p_offset;

			code->p_filesz = grown;
			code->p_memsz = grown;
		}
	}
	if (moved->count)
		add_segment(elf, segments, moved);
	return found;
}

static bool write_all(int fd, const void *data, uint64_t size, uint64_t offset)
{
	while (size) {
		ssize_t n = pwrite(fd, data, size, offset);

		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			return false;
		data += n;
		size -= n;
		offset += n;
	}
	return true;
}

/* Writing to a file drops its capabilities: put them back, with its owner, mode and dates. */
static bool restore(int fd, const struct stat *st, const char *caps, ssize_t caps_size)
{
	struct timespec times[2] = { st->st_atim, st->st_mtim };

	return !fchown(fd, st->st_uid, st->st_gid) && !fchmod(fd, st->st_mode & 07777) &&
	       (caps_size <= 0 || !fsetxattr(fd, CAPS, caps, caps_size, 0)) &&
	       !futimens(fd, times);
}

/*
 * A repaired copy replaces the file, so that what is running keeps the one it
 * started with. A file with hard links is written in place, so that they stay
 * links: from its end, where what was moved is, to the branches to it. Only
 * when it is running, and cannot be written to, does a copy replace it too.
 */
static bool save(const char *path, const uint8_t *old, const uint8_t *new,
		 const struct moved *moved, const struct stat *st)
{
	uint64_t size = st->st_size;
	char caps[256], *copy = NULL;
	ssize_t caps_size = getxattr(path, CAPS, caps, sizeof(caps));
	int fd = st->st_nlink > 1 ? open(path, O_WRONLY | O_CLOEXEC) : -1;
	bool ok = true;

	if (st->st_nlink == 1 || (fd < 0 && errno == ETXTBSY)) {
		if (asprintf(&copy, "%s.XXXXXX", path) < 0)
			return false;
		fd = mkostemp(copy, O_CLOEXEC);
		ok = fd >= 0 && write_all(fd, moved->insns, moved->count * 4, moved->offset) &&
		     write_all(fd, new, size, 0);
	} else if (fd >= 0) {
		ok = write_all(fd, moved->insns, moved->count * 4, moved->offset);
		for (uint64_t page = (size - 1) / 4096 + 1; ok && page--;) {
			uint64_t at = page * 4096, n = size - at < 4096 ? size - at : 4096;

			if (memcmp(old + at, new + at, n))
				ok = write_all(fd, new + at, n, at);
		}
	}
	if (fd < 0)
		ok = false;
	ok = ok && restore(fd, st, caps, caps_size);
	if (copy) {
		ok = ok && !rename(copy, path);
		if (!ok && fd >= 0) {
			int error = errno;

			unlink(copy);
			errno = error;
		}
		free(copy);
	}
	if (fd >= 0)
		close(fd);
	return ok;
}

static void visit(const char *path)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	uint8_t *old, *new;
	struct moved moved = { 0 };
	struct stat st;
	char magic[SELFMAG];
	long found, left;

	if (fd < 0)
		return;
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < (off_t)sizeof(Elf64_Ehdr) ||
	    pread(fd, magic, sizeof(magic), 0) != sizeof(magic) || memcmp(magic, ELFMAG, SELFMAG)) {
		close(fd);
		return;
	}
	old = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
	new = mmap(NULL, st.st_size, PROT_READ | PROT_WRITE, MAP_PRIVATE, fd, 0);
	close(fd);
	if (old == MAP_FAILED || new == MAP_FAILED) {
		fprintf(stderr, "%s: %s\n", path, strerror(errno));
		failed = true;
	} else {
		found = repair(new, st.st_size, &moved, &left);
		if (found) {
			files_affected++;
			places_found += found;
			places_left += left;
			if (check_only)
				printf("%ld %s\n", found, path);
			else if (left)
				fprintf(stderr, "%s: %ld of %ld places cannot be repaired\n", path, left, found);
			if (!check_only && found > left && !save(path, old, new, &moved, &st)) {
				fprintf(stderr, "%s: %s\n", path, strerror(errno));
				failed = true;
			}
		}
	}
	free(moved.insns);
	if (old != MAP_FAILED)
		munmap(old, st.st_size);
	if (new != MAP_FAILED)
		munmap(new, st.st_size);
}

static int walk(const char *path, const struct stat *st, int type, struct FTW *ftw)
{
	(void)st;
	(void)ftw;
	if (type == FTW_F)
		visit(path);
	return 0;
}

int main(int argc, char **argv)
{
	int first = 1;

	if (argc > 1 && !strcmp(argv[1], "--check")) {
		check_only = true;
		first++;
	}
	if (first >= argc) {
		fprintf(stderr, "usage: %s [--check] PATH... | -\n"
			"Repairs every program and library in PATH, or in the paths on standard input (-).\n"
			"--check only lists those that need it, and fails if there are any.\n", argv[0]);
		return 2;
	}
	for (int i = first; i < argc; i++) {
		if (!strcmp(argv[i], "-")) {
			char *line = NULL;
			size_t room = 0;
			ssize_t n;

			while ((n = getline(&line, &room, stdin)) > 0) {
				if (line[n - 1] == '\n')
					line[n - 1] = 0;
				visit(line);
			}
			free(line);
		} else if (nftw(argv[i], walk, 32, FTW_PHYS | FTW_MOUNT)) {
			fprintf(stderr, "%s: %s\n", argv[i], strerror(errno));
			failed = true;
		}
	}
	if (check_only)
		return files_affected ? 1 : failed;
	if (files_affected)
		printf("Repaired %ld places in %ld files.\n", places_found - places_left, files_affected);
	return failed || places_left;
}
