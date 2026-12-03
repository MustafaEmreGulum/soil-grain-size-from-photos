"""Learn how much of the half correction to borrow at 2 and 6.3 mm."""
from functools import lru_cache
from itertools import product

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from coklu_elek_deneyi import AREA, OUT, area_updates, bounds
from orta_elek_kismi_duzeltme import BANDS, alternatives
from saha_ve_egri_deneyi import SITE, folds
from tekrar_cekimi_genel_emd import corrected, factor_for
from v3_knn_esit_karisim import COLS, keys, labels, original, published, training
from gsd import DLOG, curve_to_logq, emd

TWO, SIX = COLS.index("2"), COLS.index("6.3")
STEP = np.linspace(0, 1, 21)
GRID = np.array(list(product(STEP, repeat=2)))
AREAS = pd.read_csv(OUT / "maske_elek_alanlari.csv").query("split == 'train'")
AREA_COLS = ["a_" + sieve for sieve in AREA]
TARGET = pd.DataFrame(curve_to_logq(labels.to_numpy()), index=labels.index)


@lru_cache(maxsize=None)
def curves(ids, hold, src, dst):
    assert set(ids).isdisjoint(hold)
    train = training[training.sample_id.isin(ids)]
    query = original[original.sample_id.isin(hold)]
    area_train, area_query = AREAS[AREAS.sample_id.isin(ids)], AREAS[AREAS.sample_id.isin(hold)]
    if src:
        train, query = train[train.phone.eq(src)], query[query.phone.eq(dst)]
        area_train = area_train[area_train.phone.eq(src)]
        area_query = area_query[area_query.phone.eq(dst)]
    ref = area_train.groupby("sample_id")[AREA_COLS].mean().loc[list(ids)]
    obs = area_query.groupby("sample_id")[AREA_COLS].mean()
    assert set(obs.index) == set(hold)
    index, _, raw = published.fit_predict(train, query, TARGET.loc[list(ids)], keys)
    assert set(index) == set(hold)
    factor = factor_for(ref)
    result = {}
    for soil, pred in zip(index, raw):
        area = obs.loc[soil]
        updates = area_updates(ref, area, labels.loc[list(ids)])
        base = bounds(pred, {s: updates[s] for s in ["20"] if s in updates})
        full = bounds(base, {s: updates[s] for s in BANDS[1:3] if s in updates})
        half = alternatives(base, full, ref, area)["yari"]
        current = corrected(pd.Series(pred, index=COLS), area, ref, factor, 100.)
        np.testing.assert_allclose(current[TWO + 2], half[TWO + 2], atol=1e-8, rtol=0)
        result[soil] = (current, half)
    return result


def blend(current, half, weights):
    """Broadcast over soils and weight pairs. Keep the shape below 2 mm."""
    six = current[..., SIX] + weights[..., 1] * (half[..., SIX] - current[..., SIX])
    two = current[..., TWO] + weights[..., 0] * (half[..., TWO] - current[..., TWO])
    two = np.minimum(two, six)
    old_two = current[..., TWO, None]
    shape = np.divide(current[..., :TWO], old_two, out=np.zeros_like(current[..., :TWO]),
                      where=old_two > 0)
    coarse = np.broadcast_to(current[..., SIX + 1:], (*six.shape, len(COLS) - SIX - 1))
    return np.concatenate([shape * two[..., None], two[..., None], six[..., None], coarse], axis=-1)


def learn_weights(ids, src, by_site):
    groups = {}
    for soil in ids:
        groups.setdefault(SITE[soil] if by_site else soil, []).append(soil)
    inner = {}
    for hold in groups.values():
        train = tuple(sorted(set(ids) - set(hold)))
        inner.update(curves(train, tuple(sorted(hold)), src, src))
    assert set(inner) == set(ids)
    current, half = np.moveaxis(np.array([inner[s] for s in ids]), 1, 0)
    truth = labels.loc[list(ids)].to_numpy()
    pred = blend(current[:, None, :], half[:, None, :], GRID[None, :, :])
    loss = (np.abs(pred - truth[:, None, :])[..., :-1] @ DLOG).mean(axis=0)
    common = np.flatnonzero(GRID[:, 0] == GRID[:, 1])
    return GRID[common[np.argmin(loss[common])]], GRID[np.argmin(loss)]


def two_sieves_only(current, half):
    updates = {s: (current[k] + half[k]) / 2 for s, k in [("2", TWO), ("6.3", SIX)]}
    return bounds(current, updates)


def main():
    archive = pd.read_csv(OUT / "tekrar_cekimi_genel_emd.csv").query("model == 'mevcut'")
    saved = archive.set_index(["exam", "sample_id"], verify_integrity=True)
    prior_half = pd.read_csv(OUT / "final_sinama_toprak_emd.csv").set_index(["exam", "sample_id"])
    rows = []
    previous_exam = None
    for exam, hold, ids, src, dst in folds():
        if exam != previous_exam:
            print("Sınama:", exam, flush=True)
            previous_exam = exam
        ids, hold = tuple(sorted(ids)), tuple(sorted(hold))
        shared, separate = learn_weights(ids, src, by_site=exam == "saha")
        for soil, (current, half) in curves(ids, hold, src, dst).items():
            key = exam, soil
            truth = labels.loc[soil].to_numpy()
            np.testing.assert_allclose(current, saved.loc[key, COLS].to_numpy(float), atol=1e-7, rtol=0)
            np.testing.assert_allclose(emd(truth, half)[0], prior_half.at[key, "orta_elek_yari"],
                                       atol=1e-7, rtol=0)
            options = {"referans": (None, current), "eski_yari": (None, half)}
            options["sabit_iki_elek"] = (np.array([.5, .5]), two_sieves_only(current, half))
            for name, weights in [("sabit", np.array([.5, .5])), ("ortak", shared), ("ayri", separate)]:
                pred = blend(current, half, weights)
                np.testing.assert_array_equal(pred[SIX + 1:], current[SIX + 1:])
                options[name] = (weights, pred)
            for name, (weights, pred) in options.items():
                assert np.isfinite(pred).all() and np.all(np.diff(pred) >= -1e-8)
                assert pred[0] >= 0 and pred[-1] == 100
                w2, w6 = (None, None) if weights is None else weights
                rows.append(dict(exam=exam, sample_id=soil, model=name, w2=w2, w6=w6,
                                 emd=emd(truth, pred)[0], mae2=abs(truth[TWO]-pred[TWO]),
                                 mae6=abs(truth[SIX]-pred[SIX]), **dict(zip(COLS, pred))))
    result = pd.DataFrame(rows)
    assert len(result) == 570 and not result.duplicated(["exam", "sample_id", "model"]).any()
    result.to_csv(OUT / "orta_elek_uyarlamali_sonuclar.csv", index=False, float_format="%.9f")
    print(result.groupby(["exam", "model"]).emd.mean().unstack().round(4).to_string())
    print(result.groupby(["exam", "model"])[["mae2", "mae6", "w2", "w6"]].mean().round(4).to_string())


if __name__ == "__main__":
    with threadpool_limits(1):
        main()
