"""One-to-one geometry pairing: establish all matches within tolerance before diagnosing differences.

Greedy nearest pairs can block an available pairing. Reuse the golden comparator's augmenting-path matcher and
its spatial prefilter; do not limit valid candidates to an arbitrary number of nearest centroids. Pair remaining
objects by centroid only for diagnostics, after a complete within-tolerance pairing has proved impossible.
"""
from .golden import _pairs_within


def pair_shapes(xs, ys, tolerance, distance):
    """([(x index, y index, distance)], unpaired xs, unpaired ys). Inputs are never changed."""
    weights = {}

    def close(x, y):
        d = distance(x['geom'], y['geom'])
        if d <= tolerance:
            weights[x['index'], y['index']] = d
            return True
        return False

    left = [{'geom':g, 'index':i} for i, g in enumerate(xs)]
    right = [{'geom':g, 'index':i} for i, g in enumerate(ys)]
    matched = _pairs_within(left, right, tolerance, close)
    pairs = [(i, j, weights[i, j]) for i, j in sorted(matched.items())]
    remaining_x = [i for i in range(len(xs)) if i not in matched]
    remaining_y = set(range(len(ys))) - set(matched.values())
    centres = {j:ys[j].centroid for j in remaining_y}
    for i in remaining_x:
        if not remaining_y:
            break
        centre = xs[i].centroid
        j = min(remaining_y, key=lambda j:((centre.x-centres[j].x)**2+(centre.y-centres[j].y)**2, j))
        pairs.append((i, j, distance(xs[i], ys[j])))
        remaining_y.remove(j)
    return pairs, len(xs)-len(pairs), len(ys)-len(pairs)


def max_pairing(adj, check=None):
    """Largest one-for-one pairing from candidate lists alone: adj[i] lists the right-hand indices that left item i
    may pair with. -> {left index: right index}.

    The round trip keeps these small integer lists instead of the geometry, so a handle whose parts are written far
    apart in the KMZ is still paired as a whole without holding its polygons. A free candidate is taken directly;
    otherwise a breadth-first augmenting path (as golden._pairs_within) re-pairs earlier items, so an early choice
    can never block a complete pairing that exists, and one right-hand item is never used twice."""
    match_l, match_r = {}, {}
    visits = 0
    for start, cands in enumerate(adj):
        if check and start % 256 == 0:
            check()
        free = None
        for j in cands:
            visits += 1
            if check and visits % 256 == 0:
                check()
            if j not in match_r:
                free = j
                break
        if free is not None:
            match_l[start], match_r[free] = free, start
            continue
        prev, seen, queue, end = {}, set(), [start], None
        for u in queue:
            for j in adj[u]:
                visits += 1
                if check and visits % 256 == 0:
                    check()
                if j in seen:
                    continue
                seen.add(j)
                prev[j] = u
                if j not in match_r:
                    end = j
                    break
                queue.append(match_r[j])
            if end is not None:
                break
        j = end
        while j is not None:
            u = prev[j]
            nxt = match_l.get(u)
            match_l[u], match_r[j] = j, u
            j = None if u == start else nxt
    return match_l
