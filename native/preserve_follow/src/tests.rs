use super::*;

#[test]
fn strict_cutoff_and_float32_rounding_in_a_partial_leaf() {
    let tree = Tree::from_points(&[[4096.0, 1.0, 1.0], [1.0, 1.0, 4096.0], [0.0, 3.0, 4.0]]);
    let leaf = &tree.leaves[0];
    // At 2^24, adding one twice rounds down twice. Adding two at once does not.
    // The second distance equals the limit, and the zero padding is not a hit.
    let limit = 16_777_218.0;
    let (ds, mask) = portable::candidates(leaf, [0.0; 3], limit);
    assert_eq!(&ds[..3], &[16_777_216.0, limit, 25.0]);
    assert_eq!(mask, 0b101);
    let block = std::array::from_fn(|i| ([0.0, i as f32, 0.0], i as u32));
    assert_eq!(portable::low_mask(&block, 1, 6.0), 0b11_1111);
    #[cfg(target_arch = "x86_64")]
    {
        let (simd, hits) = sse::candidates(leaf, [0.0; 3], limit);
        assert_eq!(&simd[..3], &ds[..3]);
        assert_eq!(hits, mask);
        assert_eq!(sse::low_mask(&block, 1, 6.0), 0b11_1111);
    }
}

#[test]
fn pooled_query_preserves_tie_order_and_original_fitted_rows() {
    let pool = Pool::new(2).unwrap();
    let mut fitted: [Point; 32] = std::array::from_fn(|i| {
        let x = if i % 2 == 0 { 1.0 } else { -1.0 };
        [x, 0.0, 0.0]
    });
    // SAFETY: the fitted buffer remains immutable during construction.
    let tree = unsafe { ecf_build(fitted.as_ptr(), fitted.len()) };
    assert!(!tree.is_null());
    fitted.fill([20.0; 3]);
    let mut queries = [[0.0; 3]; 513];
    for q in queries.iter_mut().skip(1).step_by(2) {
        q[0] = -1.0;
    }
    let mut distances = [-1.0_f32; 513 * 4];
    let mut rows = [u32::MAX; 513 * 4];
    // SAFETY: disjoint, correctly sized buffers and live handles through return.
    let status = unsafe {
        let status = ecf_query(
            tree,
            queries.as_ptr(),
            queries.len(),
            4,
            distances.as_mut_ptr().cast(),
            rows.as_mut_ptr().cast(),
            &pool,
        );
        ecf_destroy(tree);
        status
    };
    assert_eq!(status, 0);
    // The split swaps rows (0,31), (2,29), ..., (14,17). Midpoint ties
    // visit the positive half first; exact negative matches visit the other.
    for (i, (ds, ids)) in distances
        .chunks_exact(4)
        .zip(rows.chunks_exact(4))
        .enumerate()
    {
        if i % 2 == 0 {
            assert_eq!(ds, &[1.0; 4]);
            assert_eq!(ids, &[16, 14, 18, 12]);
        } else {
            assert_eq!(ds, &[0.0; 4]);
            assert_eq!(ids, &[31, 1, 29, 3]);
        }
    }
}

#[test]
fn max_neighbors_across_coincident_blocks_at_coordinate_limits() {
    let tree = Tree::from_points(&[[5e18; 3]; 65]);
    let pool = Pool::new(1).unwrap();
    let mut distances = [-1.0_f32; 64];
    let mut rows = [u32::MAX; 64];
    // SAFETY: one query and two independent 64-element outputs.
    let status = unsafe {
        ecf_query(
            &tree,
            &[-5e18; 3],
            1,
            64,
            distances.as_mut_ptr().cast(),
            rows.as_mut_ptr().cast(),
            &pool,
        )
    };
    assert_eq!(status, 0);
    assert_eq!(rows, std::array::from_fn(|i| i as u32));
    assert!(distances.iter().all(|&d| d > 1e19 && d.is_finite()));
}

#[test]
fn rejects_invalid_lengths_and_nulls_before_writing() {
    let point = [0.0; 3];
    let single = Tree::from_points(&[point]);
    let many = Tree::from_points(&[point; 65]);
    let pool = Pool::new(1).unwrap();
    let mut distances = [-1.0_f32; 65];
    let mut rows = [u32::MAX; 65];
    let ds = distances.as_mut_ptr().cast();
    let ids = rows.as_mut_ptr().cast();
    let too_many = u32::MAX as usize + 1;
    // SAFETY: rejected dimensions and nulls must be checked before forming
    // slices. All other handles and buffers are valid for the duration.
    unsafe {
        assert!(ecf_build(ptr::null(), 1).is_null());
        assert!(ecf_build(&point, 0).is_null());
        assert!(ecf_build(&point, too_many).is_null());
        for (n, k) in [(0, 1), (too_many, 1), (1, 0), (1, 65), (1, usize::MAX)] {
            assert_ne!(ecf_query(&many, &point, n, k, ds, ids, &pool), 0);
        }
        assert_ne!(ecf_query(&single, &point, 1, 2, ds, ids, &pool), 0);
        assert_ne!(ecf_query(ptr::null(), &point, 1, 1, ds, ids, &pool), 0);
        assert_ne!(ecf_query(&single, ptr::null(), 1, 1, ds, ids, &pool), 0);
        assert_ne!(
            ecf_query(&single, &point, 1, 1, ptr::null_mut(), ids, &pool),
            0
        );
        assert_ne!(
            ecf_query(&single, &point, 1, 1, ds, ptr::null_mut(), &pool),
            0
        );
        assert_ne!(ecf_query(&single, &point, 1, 1, ds, ids, ptr::null()), 0);
    }
    assert_eq!(distances, [-1.0; 65]);
    assert_eq!(rows, [u32::MAX; 65]);
}
