//! Preserve-follow: exact, ordered 3D nearest neighbors for fitted vertices.
mod contact;

use rayon::prelude::*;
use rayon::{ThreadPool, ThreadPoolBuilder};
use std::mem::{size_of, MaybeUninit};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::Mutex;
use std::{ptr, slice, thread};

#[cfg(not(target_arch = "x86_64"))]
use portable as lanes;
#[cfg(target_arch = "x86_64")]
use sse as lanes;

const LEAF: usize = 16;
const MAX_K: usize = 64;
const MAX_DEPTH: usize = 96;
type Point = [f32; 3];

// Move each hit as one word. Compare only the upper half: squared distances
// are nonnegative and ties must preserve traversal order, not source row order.
#[derive(Clone, Copy)]
struct Hit(u64);

impl Hit {
    fn new(distance: f32, row: u32) -> Self {
        Self(((distance.to_bits() as u64) << 32) | row as u64)
    }

    fn squared(self) -> f32 {
        f32::from_bits((self.0 >> 32) as u32)
    }
}

struct Leaf {
    axes: [[f32; LEAF]; 3],
    rows: [u32; LEAF],
    len: usize,
}

// A set bit always denotes the original lane, including during partitioning.
// Keep the order of the three float32 terms identical on every architecture.
#[cfg(any(test, not(target_arch = "x86_64")))]
mod portable {
    use super::{HitPoint, Leaf, Point, LEAF};

    pub(super) fn candidates(leaf: &Leaf, q: Point, limit: f32) -> ([f32; LEAF], u32) {
        let [x, y, z] = &leaf.axes;
        let mut result = [0.0; LEAF];
        let mut mask = 0;
        for i in 0..leaf.len {
            let dx = x[i] - q[0];
            let dy = y[i] - q[1];
            let dz = z[i] - q[2];
            result[i] = dx * dx + dy * dy + dz * dz;
            mask |= ((result[i] < limit) as u32) << i;
        }
        (result, mask)
    }

    pub(super) fn low_mask(block: &[HitPoint; LEAF], axis: usize, cut: f32) -> u32 {
        let mut mask = 0;
        for (i, (point, _)) in block.iter().enumerate() {
            mask |= ((point[axis] < cut) as u32) << i;
        }
        mask
    }
}

#[cfg(target_arch = "x86_64")]
mod sse {
    use super::{HitPoint, Leaf, Point, LEAF};
    use std::arch::x86_64::*;

    pub(super) fn candidates(leaf: &Leaf, q: Point, limit: f32) -> ([f32; LEAF], u32) {
        let [x, y, z] = &leaf.axes;
        let mut result = [0.0; LEAF];
        let mut mask = 0;
        for i in (0..leaf.len).step_by(4) {
            // SAFETY: SSE is baseline on x86-64. All four lanes, including
            // any padding, are initialized and within the 16-element arrays.
            unsafe {
                let dx = _mm_sub_ps(_mm_loadu_ps(x.as_ptr().add(i)), _mm_set1_ps(q[0]));
                let dy = _mm_sub_ps(_mm_loadu_ps(y.as_ptr().add(i)), _mm_set1_ps(q[1]));
                let dz = _mm_sub_ps(_mm_loadu_ps(z.as_ptr().add(i)), _mm_set1_ps(q[2]));
                let xy = _mm_add_ps(_mm_mul_ps(dx, dx), _mm_mul_ps(dy, dy));
                let d = _mm_add_ps(xy, _mm_mul_ps(dz, dz));
                _mm_storeu_ps(result.as_mut_ptr().add(i), d);
                let closer = _mm_cmplt_ps(d, _mm_set1_ps(limit));
                mask |= (_mm_movemask_ps(closer) as u32) << i;
            }
        }
        (result, mask & ((1 << leaf.len) - 1))
    }

    pub(super) fn low_mask(block: &[HitPoint; LEAF], axis: usize, cut: f32) -> u32 {
        let mut mask = 0;
        for i in (0..LEAF).step_by(4) {
            // SAFETY: SSE is baseline on x86-64. Each full group contributes
            // four consecutive bits, starting with the lowest source position.
            unsafe {
                let values = _mm_setr_ps(
                    block[i].0[axis],
                    block[i + 1].0[axis],
                    block[i + 2].0[axis],
                    block[i + 3].0[axis],
                );
                mask |= (_mm_movemask_ps(_mm_cmplt_ps(values, _mm_set1_ps(cut))) as u32) << i;
            }
        }
        mask
    }
}

enum Node {
    Blocks(std::ops::Range<usize>),
    // Preorder layout: the low child immediately follows its parent.
    Split { axis: usize, cut: f32, high: usize },
}

struct Tree {
    fitted: usize,
    lo: Point,
    hi: Point,
    nodes: Vec<Node>,
    leaves: Vec<Leaf>,
}

use lanes::low_mask;

// Tie order is observable in preserve-follow. Match the sliding midpoint,
// two-ended partition and high-side-on-equality traversal of pykdtree 1.4.3:
// https://github.com/storpipfugl/pykdtree/blob/v1.4.3/pykdtree/_kdtree_core.c.mako
fn partition(points: &mut [HitPoint], axis: usize, cut: f32) -> (usize, f32) {
    let mut left = 0;
    let mut right = points.len();
    let (mut high_on_left, mut low_on_right) = (0u32, 0u32);
    while right - left >= 2 * LEAF {
        if high_on_left == 0 {
            let block = points[left..].first_chunk().unwrap();
            high_on_left = !low_mask(block, axis, cut) & ((1 << LEAF) - 1);
        }
        if low_on_right == 0 {
            let block = points[..right].last_chunk().unwrap();
            low_on_right = low_mask(block, axis, cut);
        }
        // Pair the first misplaced point with the last. Retain the
        // unfinished block's mask for the next pass.
        while high_on_left != 0 && low_on_right != 0 {
            let i = high_on_left.trailing_zeros();
            let j = 31 - low_on_right.leading_zeros();
            points.swap(left + i as usize, right - LEAF + j as usize);
            high_on_left &= high_on_left - 1;
            low_on_right ^= 1 << j;
        }
        if high_on_left == 0 {
            left += LEAF;
        }
        if low_on_right == 0 {
            right -= LEAF;
        }
    }
    // The remaining 0..31 positions fit in one mask. Only nodes larger
    // than a leaf are partitioned, so both full-width reads stay in bounds.
    let len = right - left;
    if len != 0 {
        let start = left.min(points.len() - LEAF);
        let mut low = low_mask(points[start..].first_chunk().unwrap(), axis, cut) >> (left - start);
        if len > LEAF {
            low |= low_mask(points[..right].last_chunk().unwrap(), axis, cut) << (len - LEAF);
        }
        low &= (1 << len) - 1;
        let count = low.count_ones();
        // XOR with the target prefix marks exactly the misplaced pairs.
        let mut wrong = low ^ ((1 << count) - 1);
        while wrong != 0 {
            let i = wrong.trailing_zeros();
            let j = 31 - wrong.leading_zeros();
            points.swap(left + i as usize, left + j as usize);
            wrong &= wrong - 1;
            wrong ^= 1 << j;
        }
        left += count as usize;
    }
    if left != 0 && left != points.len() {
        return (left, cut);
    }
    // Slide to an extreme and isolate one point rather than create an empty child.
    let low_empty = left == 0;
    let end = if low_empty { 0 } else { points.len() - 1 };
    let mut extreme = end;
    for i in 0..points.len() {
        let delta = points[i].0[axis] - points[extreme].0[axis];
        if (low_empty && delta < 0.0) || (!low_empty && delta > 0.0) {
            extreme = i;
        }
    }
    points.swap(end, extreme);
    (if low_empty { 1 } else { end }, points[end].0[axis])
}

type HitPoint = (Point, u32);

impl Tree {
    fn from_points(input: &[Point]) -> Self {
        // The caller checks the coordinate range. Collect bounds while packing
        // the working rows, without another pass over the original coordinates.
        let mut lo = input[0];
        let mut hi = lo;
        let mut points: Vec<_> = input
            .iter()
            .enumerate()
            .map(|(i, &p)| {
                for a in 0..3 {
                    if p[a] < lo[a] {
                        lo[a] = p[a];
                    }
                    if p[a] > hi[a] {
                        hi[a] = p[a];
                    }
                }
                (p, i as u32)
            })
            .collect();
        let leaves = 2 * input.len().div_ceil(LEAF);
        let mut tree = Self {
            fitted: input.len(),
            lo,
            hi,
            nodes: Vec::with_capacity(2 * leaves - 1),
            leaves: Vec::with_capacity(leaves),
        };
        tree.build(&mut points, lo, hi, 0);
        tree
    }

    fn add_blocks(&mut self, points: &[HitPoint]) {
        let first = self.leaves.len();
        for block in points.chunks(LEAF) {
            self.leaves.push(Leaf {
                axes: [[0.0; LEAF]; 3],
                rows: [0; LEAF],
                len: block.len(),
            });
            let leaf = self.leaves.last_mut().unwrap();
            for (i, &([x, y, z], row)) in block.iter().enumerate() {
                leaf.axes[0][i] = x;
                leaf.axes[1][i] = y;
                leaf.axes[2][i] = z;
                leaf.rows[i] = row;
            }
        }
        self.nodes.push(Node::Blocks(first..self.leaves.len()));
    }

    fn build(&mut self, points: &mut [HitPoint], lo: Point, hi: Point, depth: usize) {
        // Degenerate coordinates can keep sliding by one row. Bound stack depth
        // and scan all remaining blocks in that case, never discard rows.
        if points.len() <= LEAF || depth >= MAX_DEPTH {
            return self.add_blocks(points);
        }
        let mut axis = 0;
        for a in 1..3 {
            if hi[a] - lo[a] > hi[axis] - lo[axis] {
                axis = a;
            }
        }
        if lo[axis] == hi[axis] {
            return self.add_blocks(points);
        }
        let (mid, cut) = partition(points, axis, (lo[axis] + hi[axis]) * 0.5);
        let (low, high) = points.split_at_mut(mid);
        let index = self.nodes.len();
        self.nodes.push(Node::Split { axis, cut, high: 0 });
        let mut ceiling = hi;
        ceiling[axis] = cut;
        self.build(low, lo, ceiling, depth + 1);
        self.nodes[index] = Node::Split {
            axis,
            cut,
            high: self.nodes.len(),
        };
        let mut floor = lo;
        floor[axis] = cut;
        self.build(high, floor, hi, depth + 1);
    }

    #[inline]
    fn scan(blocks: &[Leaf], q: Point, best: &mut [Hit]) {
        let last = best.len() - 1;
        for leaf in blocks {
            let (distances, mut mask) = lanes::candidates(leaf, q, best[last].squared());
            // Visit surviving lanes in original order. Insertion can tighten
            // the limit during this block, so check it again before shifting.
            while mask != 0 {
                let i = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let distance = distances[i];
                let ceiling = Hit::new(distance, u32::MAX);
                if ceiling.0 < best[last].0 {
                    let mut j = last;
                    while j > 0 && ceiling.0 < best[j - 1].0 {
                        best[j] = best[j - 1];
                        j -= 1;
                    }
                    best[j] = Hit::new(distance, leaf.rows[i]);
                }
            }
        }
    }

    fn search_batch<const WIDTH: usize>(
        &self,
        queries: &[Point],
        k: usize,
        distances: &mut [MaybeUninit<f32>],
        rows: &mut [MaybeUninit<u32>],
    ) {
        let k = if WIDTH == MAX_K { k } else { WIDTH };
        let empty = Hit::new(f32::INFINITY, u32::MAX);
        let mut scratch = [empty; WIDTH];
        let best = &mut scratch[..k];
        // One deferred sibling per split. The build depth cap bounds this
        // stack, which is reused across the batch, not cleared for each row.
        let mut pending = [(0, [0.0; 3], 0.0); MAX_DEPTH];
        for ((&q, ds), ids) in queries
            .iter()
            .zip(distances.chunks_exact_mut(k))
            .zip(rows.chunks_exact_mut(k))
        {
            best.fill(empty);
            let mut gaps = self.gaps(q);
            let mut node = 0;
            let mut depth = 0;
            'descend: loop {
                match &self.nodes[node] {
                    Node::Split { axis, cut, high } => {
                        let delta = q[*axis] - cut;
                        let (near, far) = if delta < 0.0 {
                            (node + 1, *high)
                        } else {
                            (*high, node + 1)
                        };
                        let mut bounds = gaps;
                        bounds[*axis] = delta * delta;
                        let lower = bounds[0] + bounds[1] + bounds[2];
                        pending[depth] = (far, bounds, lower);
                        depth += 1;
                        node = near;
                        continue;
                    }
                    Node::Blocks(range) => {
                        Self::scan(&self.leaves[range.clone()], q, best);
                    }
                }
                while depth > 0 {
                    depth -= 1;
                    let (far, bounds, lower) = pending[depth];
                    // Near hits may have tightened the cutoff since descent.
                    // Equal distances keep the first row visited.
                    if lower < best[k - 1].squared() {
                        node = far;
                        gaps = bounds;
                        continue 'descend;
                    }
                }
                break;
            }
            for i in 0..k {
                ds[i].write(best[i].squared().sqrt());
                ids[i].write(best[i].0 as u32);
            }
        }
    }

    fn gaps(&self, q: Point) -> Point {
        std::array::from_fn(|a| {
            let d = (self.lo[a] - q[a]).max(q[a] - self.hi[a]).max(0.0);
            d * d
        })
    }

    fn batch(
        &self,
        queries: &[Point],
        k: usize,
        distances: &mut [MaybeUninit<f32>],
        rows: &mut [MaybeUninit<u32>],
    ) {
        // Keep small hit buffers fixed-size; larger searches share one path.
        match k {
            1 => self.search_batch::<1>(queries, k, distances, rows),
            2 => self.search_batch::<2>(queries, k, distances, rows),
            3 => self.search_batch::<3>(queries, k, distances, rows),
            4 => self.search_batch::<4>(queries, k, distances, rows),
            _ => self.search_batch::<MAX_K>(queries, k, distances, rows),
        }
    }

    fn query(
        &self,
        points: &[Point],
        k: usize,
        distances: &mut [MaybeUninit<f32>],
        rows: &mut [MaybeUninit<u32>],
        pool: &ThreadPool,
    ) {
        let workers = pool.current_num_threads();
        let size = chunk_size(points.len(), k, workers);
        if size == points.len() {
            return self.batch(points, k, distances, rows);
        }
        let chunks = points
            .chunks(size)
            .zip(distances.chunks_mut(size * k))
            .zip(rows.chunks_mut(size * k));
        let helpers = workers.min(chunks.len() - 1);
        let queue = Mutex::new(chunks);
        let drain = || loop {
            // Drop the guard before searching. Each claim owns disjoint rows.
            let item = queue.lock().unwrap().next();
            let Some(((q, d), r)) = item else { break };
            self.batch(q, k, d, r);
        };
        pool.in_place_scope(|scope| {
            // Submit once. The caller can process more than one chunk while
            // workers wake, without reserving a fixed share of the batch.
            scope.spawn(|_| (0..helpers).into_par_iter().for_each(|_| drain()));
            drain();
        });
    }
}

// Each row incurs traversal plus sorted insertion work that grows with k.
fn chunk_size(n: usize, k: usize, workers: usize) -> usize {
    // Waking the pool costs more than splitting work among awake workers.
    // Require about three chunks of work before dispatch, then balance the tail.
    let grain = (1024 / (k + 6)).max(32);
    if workers == 1 || n < 3 * grain {
        return n;
    }
    // Neighboring garment vertices can have very different search costs.
    // Leave enough chunks for the caller and workers to share uneven batches.
    let chunks = (n / 32).min(4 * workers);
    n.div_ceil(chunks)
}

// Rayon signals shutdown on drop but does not wait for thread exit. Drop the
// pool first, then join every worker before the caller may unload this library.
struct Pool {
    rayon: ThreadPool,
    _workers: Workers,
}

struct Workers(Vec<thread::JoinHandle<()>>);

impl Drop for Workers {
    fn drop(&mut self) {
        for handle in self.0.drain(..) {
            let _ = handle.join();
        }
    }
}

impl Pool {
    fn new(count: usize) -> Option<Self> {
        let mut workers = Workers(Vec::with_capacity(count));
        let rayon = ThreadPoolBuilder::new()
            .num_threads(count)
            .spawn_handler(|worker| {
                workers
                    .0
                    .push(thread::Builder::new().spawn(move || worker.run())?);
                Ok(())
            })
            .build()
            .ok()?;
        rayon.broadcast(|_| ());
        Some(Self {
            rayon,
            _workers: workers,
        })
    }
}

// ABI v2 adds triangle contact queries. Python owns each opaque handle until its matching destroy call.
// Calls borrow immutable trees and pools; no destroy may overlap a borrow.
// On unwind Rayon joins scoped jobs before returning here. A failed query's
// outputs may be partial and must be discarded, not exposed as initialized.
fn boundary<T>(failure: T, call: impl FnOnce() -> T) -> T {
    catch_unwind(AssertUnwindSafe(call)).unwrap_or(failure)
}

fn valid_ptr<T>(p: *const T) -> bool {
    !p.is_null() && p.is_aligned()
}

fn valid_input(data: *const Point, n: usize) -> bool {
    valid_ptr(data)
        && (1..=u32::MAX as usize).contains(&n)
        && n <= isize::MAX as usize / size_of::<Point>()
}

#[no_mangle]
extern "C" fn ecf_abi_version() -> u32 {
    2
}

#[no_mangle]
extern "C" fn ecf_create_pool() -> *mut Pool {
    boundary(ptr::null_mut(), || {
        let count = thread::available_parallelism().map_or(1, |n| n.get().min(16));
        match Pool::new(count) {
            Some(pool) => Box::into_raw(Box::new(pool)),
            None => ptr::null_mut(),
        }
    })
}

#[no_mangle]
unsafe extern "C" fn ecf_destroy_pool(pool: *mut Pool) {
    if valid_ptr(pool) {
        // SAFETY: the caller transfers the sole, no-longer-borrowed handle.
        boundary((), || drop(unsafe { Box::from_raw(pool) }));
    }
}

// For accepted lengths the caller supplies n contiguous, immutable triples
// of finite float32 coordinates in [-5e18, 5e18] throughout the call.
#[no_mangle]
unsafe extern "C" fn ecf_build(data: *const Point, n: usize) -> *mut Tree {
    boundary(ptr::null_mut(), || {
        if !valid_input(data, n) {
            return ptr::null_mut();
        }
        // SAFETY: the input contract above holds; no borrow survives build.
        let points = unsafe { slice::from_raw_parts(data, n) };
        Box::into_raw(Box::new(Tree::from_points(points)))
    })
}

#[no_mangle]
unsafe extern "C" fn ecf_destroy(tree: *mut Tree) {
    if valid_ptr(tree) {
        // SAFETY: the caller transfers the sole, no-longer-borrowed handle.
        boundary((), || drop(unsafe { Box::from_raw(tree) }));
    }
}

// Same input contract as ecf_build. The caller also provides live handles
// and two exclusive, nonoverlapping output buffers of n*k elements each.
#[no_mangle]
unsafe extern "C" fn ecf_query(
    tree: *const Tree,
    data: *const Point,
    n: usize,
    k: usize,
    ds: *mut MaybeUninit<f32>,
    ids: *mut MaybeUninit<u32>,
    pool: *const Pool,
) -> i32 {
    boundary(2, || {
        if !valid_ptr(tree)
            || !valid_ptr(pool)
            || !valid_input(data, n)
            || !valid_ptr(ds)
            || !valid_ptr(ids)
            || !(1..=MAX_K).contains(&k)
            || n > isize::MAX as usize / size_of::<u32>() / k
        {
            return 1;
        }
        // SAFETY: both handles remain live and shared throughout the call.
        let (tree, pool) = unsafe { (&*tree, &*pool) };
        if k > tree.fitted {
            return 1;
        }
        // SAFETY: lengths and alignment checked above, both output types are
        // four bytes, and the caller guarantees storage, lifetime and access.
        let points = unsafe { slice::from_raw_parts(data, n) };
        let distances = unsafe { slice::from_raw_parts_mut(ds, n * k) };
        let rows = unsafe { slice::from_raw_parts_mut(ids, n * k) };
        tree.query(points, k, distances, rows, &pool.rayon);
        0
    })
}

#[cfg(test)]
mod tests;
