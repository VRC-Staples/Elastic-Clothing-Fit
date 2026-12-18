//! Test one continuous triangle pair per row. A separating projection of
//! sufficient length certifies clearance; a candidate still needs repair.
use super::{boundary, valid_ptr};
use std::{mem::MaybeUninit, slice};

type V = [f64; 3];
type Triangle = [V; 3];

fn sub(a: V, b: V) -> V {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

fn cross(a: V, b: V) -> V {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn dot(a: V, b: V) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn edges(t: &Triangle) -> Triangle {
    [sub(t[1], t[0]), sub(t[2], t[1]), sub(t[0], t[2])]
}

fn close(a: &Triangle, b: &Triangle, margin: f64) -> bool {
    let ea = edges(a);
    let eb = edges(b);
    let an = cross(ea[0], ea[1]);
    let bn = cross(eb[0], eb[1]);
    let rel = b.map(|v| sub(v, a[0]));
    let separated = |axis| {
        let x = dot(ea[0], axis);
        let y = -dot(ea[2], axis);
        let [p, q, r] = rel.map(|v| dot(v, axis));
        let gap = (x.min(y).min(0.) - p.max(q).max(r)).max(p.min(q).min(r) - x.max(y).max(0.));
        gap > 0. && gap >= margin * dot(axis, axis).sqrt()
    };
    if separated(an) || separated(bn) {
        return false;
    }
    for i in 0..3 {
        if separated(cross(an, ea[i])) || separated(cross(bn, eb[i])) {
            return false;
        }
        for edge in eb {
            if separated(cross(ea[i], edge)) {
                return false;
            }
        }
    }
    true
}

// The caller supplies n initialized, immutable f64 triangles per side and n
// margins, plus a separate writable buffer of n bytes. No retained pointers.
#[no_mangle]
unsafe extern "C" fn ecf_close_pairs(
    a: *const Triangle,
    b: *const Triangle,
    margins: *const f64,
    n: usize,
    out: *mut MaybeUninit<u8>,
) -> i32 {
    boundary(2, || {
        if !valid_ptr(a)
            || !valid_ptr(b)
            || !valid_ptr(margins)
            || !valid_ptr(out)
            || n > isize::MAX as usize / size_of::<Triangle>()
        {
            return 1;
        }
        // SAFETY: lengths and alignment checked above; the caller guarantees
        // validity and exclusive output access for the duration of the call.
        let (a, b, margins, out) = unsafe {
            (
                slice::from_raw_parts(a, n),
                slice::from_raw_parts(b, n),
                slice::from_raw_parts(margins, n),
                slice::from_raw_parts_mut(out, n),
            )
        };
        for i in 0..n {
            out[i].write(u8::from(close(&a[i], &b[i], margins[i])));
        }
        0
    })
}
