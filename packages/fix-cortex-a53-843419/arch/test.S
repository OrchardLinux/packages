/*
 * The sequence of Cortex-A53 erratum 843419 four times: near its data and far
 * from it, each with and without an instruction between. Exits with the sum of
 * what is loaded, 42, through main or, without a C library, through start.
 */

	.text
	.globl	start
start:
	bl	main
	mov	x8, #93
	svc	#0

	.globl	main
main:
	sub	sp, sp, #16
	mov	x0, #0
	b	3f
	.balign	4096
	.space	4096 - 8
3:	adrp	x1, near
	str	x3, [sp, #8]
	ldr	x2, [x1, #:lo12:near]
	add	x0, x0, x2
	b	4f
	.balign	4096
	.space	4096 - 4
4:	adrp	x1, near
	str	x3, [sp, #8]
	add	x3, x3, #1
	ldr	x2, [x1, #:lo12:near]
	add	x0, x0, x2
	b	5f
	.balign	4096
	.space	4096 - 8
5:	adrp	x1, far
	str	x3, [sp, #8]
	ldr	x2, [x1, #:lo12:far]
	add	x0, x0, x2
	b	6f
	.balign	4096
	.space	4096 - 4
6:	adrp	x1, far
	str	x3, [sp, #8]
	add	x3, x3, #1
	ldr	x2, [x1, #:lo12:far]
	add	x0, x0, x2
	add	sp, sp, #16
	ret

	.data
	.balign	8
near:	.quad	1
	.space	2 << 20
far:	.quad	20
	.section .note.GNU-stack, "", %progbits
