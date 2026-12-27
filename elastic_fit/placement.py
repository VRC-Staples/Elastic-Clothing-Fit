"""Place an upright long-sleeved garment using the two visible meshes only."""

import numpy as np


SLEEVE_MODES = {"LANDMARKS", "BODYSUIT"}


class _Sections:
    def __init__(self, points, faces):
        self.points = points
        low, high = points[:, 0].min(), points[:, 0].max()
        self.center = (low + high) / 2
        self.span = (high - low) / 2
        if self.span <= 0 or not len(faces):
            raise ValueError('Choose a body and long sleeves with visible faces.')
        # A section through actual edges is independent of vertex density.
        a, b = faces.ravel(), faces[:, [1, 2, 0]].ravel()
        self.a, self.b = a, b
        self.lo = np.minimum(points[a, 0], points[b, 0])
        self.hi = np.maximum(points[a, 0], points[b, 0])

    def cut(self, fraction):
        x = self.center + fraction * self.span
        rows = (self.lo <= x) & (self.hi > x)
        a, b = self.points[self.a[rows]], self.points[self.b[rows]]
        if not len(a):
            raise ValueError('Cannot follow both arms. Use Manual to place the garment.')
        return a + (b - a) * ((x - a[:, 0]) / (b[:, 0] - a[:, 0]))[:, None]

    def check_torso(self):
        center = self.cut(0)
        if np.ptp(center[:, 2]) < self.span * 0.25:
            raise ValueError("Choose a torso with both arms out to the sides. Use Manual for other garments.")
        return center

    def depth(self, z):
        # Intersect the panels even when a coarse mesh has no row at this
        # height. Ignore the arms, which may slope down beside the waist.
        below = self.points[:, 2] < z
        rows = below[self.a] != below[self.b]
        a, b = self.points[self.a[rows]], self.points[self.b[rows]]
        xy = a[:, :2] + (b[:, :2] - a[:, :2]) * ((z - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None]
        core = xy[np.abs(xy[:, 0] - self.center) < 0.16 * self.span, 1]
        if len(core):
            front, back = core.min(), core.max()
            if back > front:
                return front, back
        return None

    def arm(self, side, *, sleeve):
        # Find the narrow wrist before the hand widens. A sleeve ends at its cuff.
        stops = (0.36, 0.55, 0.78, 0.97) if sleeve else (0.36, 0.55, *np.linspace(0.69, 0.85, 9))
        sections = [self.cut(side * x) for x in stops]
        low = np.array([q.min(axis=0) for q in sections])
        high = np.array([q.max(axis=0) for q in sections])
        centers = (low + high) / 2
        widths = high - low
        if np.any(widths[:, 1:] > self.span * 0.48) or np.any(widths[:, 1:] < self.span * 0.01):
            raise ValueError('Cannot separate the sleeves or arms from the torso. Spread both arms and try again.')
        end = -1 if sleeve else 2 + np.argmin(widths[2:, 1])
        if not sleeve and (end == len(widths) - 1 or widths[end, 1] > 0.9 * widths[end + 1:, 1].max()):
            raise ValueError("Cannot locate the wrists. Use a body with open hands or choose Manual.")
        wrist = centers[end]
        axis = wrist - centers[0]
        if abs(axis[2]) > 1.25 * abs(axis[0]) or abs(axis[1]) > 0.4 * abs(axis[0]):
            raise ValueError('Use a front-facing pose with both arms out and elbows straight.')
        if np.linalg.norm(centers[1] - centers[0] - axis * ((stops[1] - stops[0]) / (stops[end] - stops[0]))) > 0.09 * self.span:
            raise ValueError('Straighten the elbows or use Manual to place the sleeves.')
        shoulder = centers[0] - axis * ((stops[0] - 0.19) / (stops[end] - stops[0]))
        return shoulder, wrist


def _blend(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


def _place_top(source, target, chest, neck, scale, bottom):
    # A shorter reach need not mean a smaller torso. Keep the original
    # girth and let the hem rise by at most a tenth of the shirt length.
    girth = max(1.0, scale)
    height = max(0.9, scale)
    placed = source.points - chest
    placed *= (girth, girth, height)
    placed += neck
    length = (chest[2] - bottom) * height
    down = (neck[2] - placed[:, 2]) / length

    # Split the shoulder-width change between the torso and sleeve. Leave
    # room for a lowered upper arm without narrowing the shirt at the hips.
    shoulder = target.span / source.span
    if shoulder < girth:
        taper = (np.sqrt(shoulder * girth) - girth) * _blend((0.65 - down) / 0.5)
        placed[:, 0] += (source.points[:, 0] - chest[0]) * taper

    # Center the chest and lower torso independently. Expand tight panels
    # about their own center, never cinch loose fabric to the body. Fade
    # out across the shoulders so the collar still follows the neckline.
    levels, gains, shifts = [], [], []
    for level in (0.15, 0.8):
        src = source.depth(chest[2] - level * (chest[2] - bottom))
        dst = target.depth(neck[2] - level * length)
        if src is None or dst is None:
            continue
        depth = (src[1] - src[0]) * girth
        gain = np.clip((dst[1] - dst[0] + 0.04 * target.span) / depth, 1, 1.35)
        center = (sum(src) / 2 - chest[1]) * girth
        levels.append(level)
        gains.append(gain)
        shifts.append(sum(dst) / 2 - neck[1] - center * gain)
    if levels:
        shift = np.interp(down, levels, shifts)
        shift += (placed[:, 1] - neck[1]) * (np.interp(down, levels, gains) - 1)
        placed[:, 1] += shift * _blend((down + 0.2) / 0.3)
    return placed


def place(garment, panels, body, skin, *, one_piece, reach=1.0):
    """Map the torso and each sleeve separately, fading between them at the shoulders."""
    source, target = _Sections(garment, panels), _Sections(body, skin)
    bottom = source.check_torso()[:, 2].min()
    midline = target.check_torso()
    sleeves = [source.arm(side, sleeve=True) for side in (-1, 1)]
    arms = [target.arm(side, sleeve=False) for side in (-1, 1)]
    chest, neck = (np.mean([pair[0] for pair in pairs], axis=0) for pairs in (sleeves, arms))
    scale = sum(np.linalg.norm(w - s) for s, w in arms) / sum(np.linalg.norm(w - s) for s, w in sleeves)
    if not 0.5 < scale < 2:
        raise ValueError('Match the scale of the clothing and body before placing the sleeves.')
    if chest[2] - bottom < 0.25 * source.span or neck[2] - body[:, 2].min() < target.span:
        raise ValueError('Choose a full upright body and a top with two long sleeves.')
    if not one_piece:
        placed = _place_top(source, target, chest, neck, scale, bottom)
    else:
        placed = (garment - chest) * scale + neck
        # The first fabric across the center line belongs under the pelvis.
        pelvis = midline[:, 2].min()
        if not 0.5 * source.span < chest[2] - bottom < 1.25 * source.span or not 0.4 * target.span < neck[2] - pelvis < 1.2 * target.span:
            raise ValueError('Cannot locate the seat. Use Long Sleeves for a separate top or place it manually.')
        length = neck[2] - pelvis
        drop = 0.012 * length
        placed[:, 2] = neck[2] + (garment[:, 2] - chest[2]) * (length + drop) / (chest[2] - bottom)
        # Follow the changing depth of the torso, not the hands or loose hood.
        anchors = np.array([0.15, 0.53, 0.8])
        profiles = []
        core_width = 0.16 * length
        rear_width = core_width
        for points in (placed, body):
            core = points[np.abs(points[:, 0] - neck[0]) < core_width]
            profile = []
            for height in anchors:
                level = pelvis + height * length
                band = core[np.abs(core[:, 2] - level) < 0.065 * length]
                if not len(band):
                    raise ValueError('Cannot find a continuous torso. Use Manual for separate pieces.')
                front, back = band[:, 1].min(), band[:, 1].max()
                if height == anchors[0]:
                    # A narrow back panel sits between the hips. Do not fit
                    # its depth to the outermost point of either hip.
                    lateral = np.abs(band[:, 0] - neck[0])
                    rear = band[:, 1] > (front + back) / 2
                    if points is placed:
                        rear_width = max(0.025 * length, lateral[rear].max(initial=0))
                    else:
                        under_panel = band[rear & (lateral <= rear_width), 1]
                        if len(under_panel):
                            back = under_panel.max()
                            # Split the difference between the raised sides
                            # and the center instead of tracing the crease.
                            middle = midline[np.abs(midline[:, 2] - level) < 0.065 * length, 1]
                            if len(middle):
                                back = (back + min(back, middle.max())) / 2
                profile.append((front, back))
            profiles.append(np.array(profile))
        src, dst = profiles
        depth = np.maximum(np.ptp(src, axis=1), length * 0.05)
        room = np.clip((np.ptp(dst, axis=1) + 0.04 * length) / depth, 1, 1.35)
        height = (placed[:, 2] - pelvis) / length
        center = np.interp(height, anchors, src.mean(axis=1))
        shift = np.interp(height, anchors, dst.mean(axis=1)) - center
        shift += (placed[:, 1] - center) * (np.interp(height, anchors, room) - 1)
        placed[:, 1] += shift * (1 - _blend((height - 0.8) / 0.2))

        # Shorter arms do not imply an equally narrow chest. Restore part
        # of the lost width and leave room above the shoulder joint.
        if scale < 1:
            placed[:, 0] += (garment[:, 0] - chest[0]) * (0.4 * (1 - scale)) * _blend((height - 0.4) / 0.3)
        placed[:, 2] += 0.035 * length * _blend((height - 0.65) / 0.25)

        # Leave room for the turned-up edges of the bridge, not just its
        # lowest center point. Fade out before the first torso anchor.
        bridge = placed[placed[:, 2] < pelvis - drop + 0.02 * length, 0]
        half_width = np.abs(bridge - neck[0]).max(initial=0)
        extra = np.clip(half_width - drop, 0, 0.03 * length - drop)
        placed[:, 2] -= extra * _blend(1 - height / anchors[0])

    for side, (start, cuff), (shoulder, wrist) in zip((-1, 1), sleeves, arms):
        rows = (garment[:, 0] - source.center) * side > 0.11 * source.span
        points = garment[rows]
        direction = wrist - shoulder
        along = (points[:, 0] - start[0]) / (cuff[0] - start[0])
        lateral = points - (start + along[:, None] * (cuff - start))
        # Rotate the cross section with the arm instead of shearing the cuff.
        angle = np.arctan2(direction[2], abs(direction[0])) - np.arctan2(cuff[2] - start[2], abs(cuff[0] - start[0]))
        lateral[:, 0] = -side * np.sin(angle) * lateral[:, 2]
        lateral[:, 2] *= np.cos(angle)
        # Keep cuff width even on a shorter arm. Blend by distance from the
        # sleeve axis so a downward-sloping source sleeve still reaches the wrist.
        sleeve = shoulder + along[:, None] * reach * direction + max(scale, 1.0) * lateral
        weight = _blend((along + 0.1) / 0.36)
        upper = _blend((points[:, 2] - chest[2]) / source.span * 5 + 1.35)
        weight *= upper + (1 - upper) * _blend(along / 0.4)
        placed[rows] += weight[:, None] * (sleeve - placed[rows])
    return placed


def seat_width_mask(points, center):
    """Keep the center strip at its placed width and fade out across the hips."""
    height = np.ptp(points[:, 2])
    up = (points[:, 2] - points[:, 2].min()) / height
    side = np.abs(points[:, 0] - center) / height
    return _blend((0.45 - up) / 0.15) * _blend((0.16 - side) / 0.08)


def sleeve_masks(points):
    """Keep cuffs open and blend back to the wrap before the underarm."""
    low, high = points[:, 0].min(), points[:, 0].max()
    reach = np.abs(2 * points[:, 0] - (low + high)) / (high - low)
    return _blend((reach - 0.83) / 0.12), _blend((reach - 0.23) / 0.23)
