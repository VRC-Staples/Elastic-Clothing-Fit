"""Decide only from measured whole-wrap evidence, never the nominal Fit Amount."""


def status(report):
    sample = report['preview']
    if report['incomplete'] or sample['below_gap'] is None or report['deformation']['edge_max_pct'] is None:
        return 'INCOMPLETE'
    if sample['below_gap'] or report['reasons']:
        return 'REVIEW'
    return 'CLEAR'


def _cost(report):
    # Compare each indexed boundary separately. A better hem must not hide a
    # worse cuff. The original triangulation is shared across all strain tests.
    material = report['deformation']
    return (report['preview']['crossings'], material['edge_max_pct'], material['edge_p95_pct'],
            max(0., 1 - material['min_stretch']), max(0., material['max_stretch'] - 1), material['max_shear'],
            *(max(0., rim['loss_pct']) for rim in report['openings']))


def choose(current, trials):
    """Leave trade-offs to the artist; never turn a failed or missing check into a win."""
    options = []
    if status(current) == 'CLEAR':
        options.append((None, _cost(current)))
    for row in trials:
        if row['status'] != 'CLEAR':
            continue
        if row['matches_original'] and status(current) != 'CLEAR':
            return 'ORIGINAL', None, 'A clear trial reproduces Original. Cancel to keep the original garment.'
        options.append((row['amount'], _cost(row['comparison'])))
    if not options:
        if current['original']['below_gap'] == 0 and current['preview']['below_gap']:
            return 'ORIGINAL', None, 'Original met the gap. Keep Original to avoid the new shortfall.'
        return 'WITHHELD', None, 'No tested strength passed all checks. Inspect the starting position and gaps.'
    # A tie between different settings is not evidence for picking one. Avoid
    # recommending a slider change when the current setting is equally good.
    best = tuple(map(min, zip(*(cost for _, cost in options), strict=True)))
    winners = [amount for amount, cost in options if cost == best]
    if None in winners:
        return 'CURRENT', None, 'Keep the current setting. No tested strength improves it without a trade-off.'
    if len(winners) != 1:
        return 'WITHHELD', None, 'No single strength wins on every measure. Compare the trade-offs.'
    amount, = winners
    return 'AMOUNT', amount, f'Try Fit Amount {amount:.2f}. Inspect the silhouette and placement before Apply.'
