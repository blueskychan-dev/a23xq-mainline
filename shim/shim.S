/*
 * dtb-swap shim for Samsung ABL (a23xq).
 *
 * ABL only starts a kernel when it gets the stock dtb. This payload looks like
 * an arm64 Image to ABL; at run time it ignores ABL's dtb (x0), moves the real
 * kernel to a 2 MiB aligned address if needed, and boots it with the mainline
 * dtb that is stored inside the payload.
 *
 * Payload layout (built by shim/mkpayload.py):
 *   0x00000000  this code (Image header + shim), < 4 KiB
 *   DTB_OFF     mainline dtb
 *   KERNEL_OFF  mainline Image (2 MiB into the payload)
 *
 * Entry state (arm64 boot protocol): MMU off, D-cache off, x0 = ABL's dtb.
 */
	.text
	.globl	_start
_start:
	/* arm64 Image header, 64 bytes */
	b	entry			/* code0 */
	.long	0			/* code1 */
	.quad	0			/* text_offset */
image_size:
	.quad	0			/* image_size: patched by mkpayload.py */
	.quad	0xa			/* flags: LE, 4K pages, place anywhere */
	.quad	0			/* res2 */
	.quad	0			/* res3 */
	.quad	0			/* res4 */
	.ascii	"ARM\x64"		/* magic */
	.long	0			/* res5 (PE offset) */

	/* Values patched by mkpayload.py */
	.balign	8
dtb_off:	.quad	0
kernel_off:	.quad	0
kernel_len:	.quad	0		/* bytes to copy, multiple of 64 */
reserve:	.quad	0		/* lowest offset the kernel may be moved to */

	.balign	64
entry:
	adr	x10, _start		/* x10 = payload base */

	ldr	x1, dtb_off
	add	x20, x10, x1		/* x20 = mainline dtb */

	ldr	x1, kernel_off
	add	x11, x10, x1		/* x11 = kernel as stored */

	/* dest = ALIGN_UP(base + reserve, 2 MiB); always <= x11 */
	ldr	x1, reserve
	add	x12, x10, x1
	mov	x2, #0x1fffff
	add	x12, x12, x2
	bic	x12, x12, x2		/* x12 = destination */

	cmp	x12, x11
	b.eq	jump

	/* Move the kernel down. dest < src, so copy forwards. */
	ldr	x3, kernel_len
	mov	x4, x11
	mov	x5, x12
1:	ldp	x6, x7, [x4], #16
	ldp	x8, x9, [x4], #16
	stp	x6, x7, [x5], #16
	stp	x8, x9, [x5], #16
	subs	x3, x3, #32
	b.gt	1b

jump:
	/* The kernel's code just moved: drop stale instruction cache lines */
	dsb	sy
	ic	iallu
	dsb	sy
	isb

	mov	x0, x20			/* x0 = mainline dtb */
	mov	x1, xzr
	mov	x2, xzr
	mov	x3, xzr
	br	x12
