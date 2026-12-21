# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turn round Grease Pencil strokes into simple, unioned TrueType contours."""

from math import hypot

# Coordinates are in ems. Isolines are interpolated between samples before
# reduction, so obliques and round ends do not become bitmap stair steps.
SCALE = 360
MARGIN = 4
BOTTOM = -0.24
TOP = 0.96
UPM = 1000


def _paint(field, a, b):
    import numpy as np
    x, y, r = a
    u, v, s = b
    left = max(0, int(min(x - r, u - s)) - 1)
    right = min(field.shape[1], int(max(x + r, u + s)) + 3)
    bottom = max(0, int(min(y - r, v - s)) - 1)
    top = min(field.shape[0], int(max(y + r, v + s)) + 3)
    px = np.arange(left, right, dtype=np.float32)[None, :] - x
    py = np.arange(bottom, top, dtype=np.float32)[:, None] - y
    dx, dy, dr = u - x, v - y, s - r
    d = dx * dx + dy * dy - dr * dr
    if d <= 1e-8:
        t = float(s > r)
    else:
        # Minimize distance squared minus the linearly varying radius squared.
        t = np.clip((px * dx + py * dy + r * dr) / d, 0, 1)
    dist = np.hypot(px - t * dx, py - t * dy) - (r + t * dr)
    part = field[bottom:top, left:right]
    np.minimum(part, dist, out=part)


def _reduce(points, tolerance=1.15):
    """Ramer–Douglas–Peucker in font units. Work iteratively on two open arcs."""
    points.append(points[0])
    x, y = points[0]
    middle = max(range(len(points)), key=lambda i: hypot(points[i][0]-x, points[i][1]-y))
    keep = {0, middle}
    todo = [(0, middle), (middle, len(points)-1)]
    while todo:
        i, j = todo.pop()
        x, y = points[i]
        dx, dy = points[j][0] - x, points[j][1] - y
        length_sq = dx*dx + dy*dy
        far, split = tolerance * tolerance, None
        for k in range(i+1, j):
            a, b = points[k][0]-x, points[k][1]-y
            dot = a * dx + b * dy
            if dot <= 0:
                dist = a*a + b*b
            elif dot >= length_sq:
                dist = (a-dx)**2 + (b-dy)**2
            else:
                dist = (a*dy - b*dx)**2 / length_sq
            if dist > far:
                far, split = dist, k
        if split is not None:
            keep.add(split)
            todo.extend(((i, split), (split, j)))
    return [points[k] for k in sorted(keep)]


def _loops(field):
    import numpy as np
    inside = (field < 0).astype(np.uint8)
    cases = inside[:-1, :-1] | inside[:-1, 1:] * 2 | inside[1:, 1:] * 4 | inside[1:, :-1] * 8
    # Edge IDs go counterclockwise from the bottom. Keep ink on the
    # right, so exterior rings are clockwise and counters run the other way.
    paths = ((), (3, 0), (0, 1), (3, 1), (1, 2), (3, 0, 1, 2), (0, 2), (3, 2),
             (2, 3), (2, 0), (0, 1, 2, 3), (2, 1), (1, 3), (1, 0), (0, 3), ())
    links = {}
    for y, x in np.argwhere((cases != 0) & (cases != 15)).tolist():
        edges = ((x, y, 0), (x+1, y, 1), (x, y+1, 0), (x, y, 1))
        path = paths[cases[y, x]]
        for k in range(0, len(path), 2):
            links[edges[path[k]]] = edges[path[k+1]]
    while links:
        start = edge = next(iter(links))
        points = []
        while True:
            x, y, axis = edge
            a = float(field[y, x])
            b = float(field[y + axis, x + 1 - axis])
            t = a / (a - b)
            p = (round((x + t*(1-axis) - MARGIN) * UPM / SCALE),
                 round(((y + t*axis - MARGIN) / SCALE + BOTTOM) * UPM))
            if not points or p != points[-1]:
                points.append(p)
            edge = links.pop(edge)
            if edge == start:
                break
        if len(points) > 2:
            points = _reduce(points)
            if len(points) >= 3:
                yield points


def outline(strokes, width, pressure):
    """Each path holds (x, y, pressure ratio), with cyclic strokes already closed."""
    import numpy as np
    field = np.full((round((TOP-BOTTOM)*SCALE) + MARGIN*2+1, SCALE + MARGIN*2+1),
                    SCALE, dtype=np.float32)
    for stroke in strokes:
        prev = None
        for x, y, ratio in stroke:
            r = 0.5 * width * (max(.16, min(2.5, ratio)) if pressure else 1)
            if x-r < -.001 or x+r > 1.001 or y-r < BOTTOM-.001 or y+r > TOP+.001:
                raise ValueError("Ink extends outside the box. Move it inward or reduce the weight.")
            p = (x*SCALE + MARGIN, (y-BOTTOM)*SCALE + MARGIN, r*SCALE)
            if prev is not None or len(stroke) == 1:
                _paint(field, prev or p, p)
            prev = p
    contours = list(_loops(field))
    if not contours:
        raise ValueError("No printable ink in this cell")
    if len(contours) > 1024 or sum(map(len, contours)) > 30000:
        raise ValueError("Too much detail. Simplify the strokes in this cell.")
    return contours
