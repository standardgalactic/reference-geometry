"""Failure behaviour of families of implementations with support sets.

Reproduces the computational illustration. Standard library plus numpy.

Sampling: each family has m in {3,4,5} implementations (equal probability); each
implementation draws a support set of size 2 or 3 (equal probability) uniformly
from NSUP=8 supports, independently, so identical support sets are permitted
within a family. Seed fixed. Exact failure probability under independent support
failure and the rule 'function fails when every implementation is disabled' is
computed from the counts n_k of disabling sets of size k.

Pairwise classes: Jaccard matrices are exact rationals (fractions.Fraction),
canonicalised as the lexicographic minimum over all relabellings of the
implementations. Hypergraph classes: the implementation-by-support incidence
matrix is canonicalised up to row and column permutation (minimum over row
permutations of the sorted tuple of columns), so repeated draws of isomorphic
hypergraphs are counted once in the ambiguity statistics.

Regressions: ordinary least squares with intercept on log10 of the failure
probability, over all sampled families, in sample.
"""
import itertools, random, json
from fractions import Fraction
import numpy as np

SEED, NSUP, NFAM = 20261212, 8, 30000
EPSILONS = [0.001, 0.01, 0.05, 0.1, 0.2, 0.4]
rng = random.Random(SEED)
subsets = [frozenset(c) for r in range(NSUP + 1) for c in itertools.combinations(range(NSUP), r)]

def jaccard(a, b):
    return Fraction(len(a & b), len(a | b))

def counts(fam):
    n = [0] * (NSUP + 1)
    for F in subsets:
        if all(S & F for S in fam):
            n[len(F)] += 1
    return n

def pf(n, eps):
    return sum(n[k] * eps ** k * (1 - eps) ** (NSUP - k) for k in range(NSUP + 1))

def canon_pairwise(fam):
    m = len(fam)
    J = [[jaccard(fam[i], fam[j]) for j in range(m)] for i in range(m)]
    return (m, min(tuple(J[p[i]][p[j]] for i in range(m) for j in range(m))
                   for p in itertools.permutations(range(m))))

def canon_hypergraph(fam):
    m = len(fam)
    used = sorted(set().union(*fam))
    best = None
    for p in itertools.permutations(range(m)):
        cols = tuple(sorted(tuple(1 if u in fam[p[i]] else 0 for i in range(m)) for u in used))
        if best is None or cols < best:
            best = cols
    return (m, best)

tri = [frozenset({0, 1}), frozenset({1, 2}), frozenset({0, 2})]
star = [frozenset({0, 1}), frozenset({0, 2}), frozenset({0, 3})]
control = {e: (pf(counts(tri), e), pf(counts(star), e)) for e in (0.01, 0.05, 0.10, 0.20)}

fams, ns, feat = [], [], []
for _ in range(NFAM):
    m = rng.choice([3, 4, 5])
    fam = [frozenset(rng.sample(range(NSUP), rng.choice([2, 3]))) for _ in range(m)]
    n = counts(fam)
    kappa = next(k for k in range(NSUP + 1) if n[k] > 0)
    J = np.array([[float(jaccard(a, b)) for b in fam] for a in fam])
    p = np.ones(m) / m
    off = J[np.triu_indices(m, 1)]
    feat.append((m, 1.0 / (p @ J @ p), off.mean(), off.min(), off.max(), kappa, n[kappa]))
    fams.append(fam); ns.append(n)
F = np.array(feat)
m_, D2, mean, mn, mx, kap, mul = (F[:, i] for i in range(7))

def r2fit(y, cols):
    X = np.column_stack([np.ones(len(y))] + cols)
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return 1 - (y - X @ b).var() / y.var()

per_eps = {}
for e in EPSILONS:
    y = np.log10([pf(n, e) for n in ns])
    theory = kap * np.log10(e) + np.log10(mul)
    per_eps[e] = {
        "count": r2fit(y, [m_]),
        "count+D2": r2fit(y, [m_, D2]),
        "count+D2+pairwise": r2fit(y, [m_, D2, mean, mn, mx]),
        "kappa": r2fit(y, [kap]),
        "kappa+log m": r2fit(y, [kap, np.log(mul)]),
        "unfitted kappa*log10(eps)+log10(m_kappa)": 1 - ((y - theory) ** 2).mean() / y.var(),
    }

# ambiguity among distinct hypergraphs (isomorphism classes counted once)
hyp = {}
for fam, n in zip(fams, ns):
    hyp.setdefault(canon_hypergraph(fam), (canon_pairwise(fam), n))
classes = {}
for h, (pc, n) in hyp.items():
    classes.setdefault(pc, []).append(n)
multi = [g for g in classes.values() if len(g) >= 2]
def kap_of(n): return next(k for k in range(NSUP + 1) if n[k] > 0)
mixed = [g for g in multi if len({kap_of(n) for n in g}) >= 2]
E_AMB = 0.05
ratios = [max(pf(n, E_AMB) for n in g) / min(pf(n, E_AMB) for n in g) for g in multi]
# --- out-of-sample (split by hypergraph class) and representational error floor ---
split_rng = random.Random(SEED + 1)
hc = [canon_hypergraph(fam) for fam in fams]
pc = [canon_pairwise(fam) for fam in fams]
side = {}
for h in sorted(set(hc), key=repr):
    side[h] = split_rng.random() < 0.5
train = np.array([side[h] for h in hc]); test = ~train
def oos_r2(y, cols):
    X = np.column_stack([np.ones(len(y))] + cols)
    b, *_ = np.linalg.lstsq(X[train], y[train], rcond=None)
    r = y[test] - X[test] @ b
    return 1 - (r ** 2).sum() / ((y[test] - y[test].mean()) ** 2).sum()
groups = {}
for idx, c in enumerate(pc):
    groups.setdefault(c, []).append(idx)
extra = {}
for e in EPSILONS:
    y = np.log10([pf(n, e) for n in ns])
    floor = 0.0
    for idxs in groups.values():
        floor += ((y[idxs] - y[idxs].mean()) ** 2).sum()
    floor /= len(y)
    # class-mean predictor trained on train half, applied to test families whose class was seen
    tr_mean = {}
    for c, idxs in groups.items():
        t = [i for i in idxs if train[i]]
        if t: tr_mean[c] = y[t].mean()
    seen = [i for i in np.where(test)[0] if pc[i] in tr_mean]
    pred = np.array([tr_mean[pc[i]] for i in seen])
    sse = ((y[seen] - pred) ** 2).sum()
    sst = ((y[seen] - y[seen].mean()) ** 2).sum()
    extra[e] = {
      "oos_count+D2+pairwise": oos_r2(y, [m_, D2, mean, mn, mx]),
      "oos_kappa": oos_r2(y, [kap]),
      "oos_kappa+log m": oos_r2(y, [kap, np.log(mul)]),
      "total_var": float(y.var()),
      "pairwise_class_error_floor_var(in-sample)": float(floor),
      "pairwise_class_best_R2(in-sample)": float(1 - floor / y.var()),
      "oos_class_mean_R2_on_seen_classes": float(1 - sse / sst),
      "oos_class_mean_coverage": len(seen) / int(test.sum()),
    }
out = {
 "control": {str(k): v for k, v in control.items()},
 "n_sampled": NFAM, "distinct_hypergraphs": len(hyp),
 "pairwise_classes_with_two_or_more_distinct_hypergraphs": len(multi),
 "of_which_with_differing_kappa": len(mixed),
 "max_ratio_at_eps_0.05": float(max(ratios)),
 "log10_max_ratio": float(np.log10(max(ratios))),
 "single_point_of_failure_families": int((kap == 1).sum()),
 "R2_by_eps": {str(e): v for e, v in per_eps.items()},
 "extra_by_eps": {str(e): v for e, v in extra.items()},
 "n_pairwise_classes": len(groups),
 "train_families": int(train.sum()), "test_families": int(test.sum()),
}
print(json.dumps(out, indent=1, default=float))
