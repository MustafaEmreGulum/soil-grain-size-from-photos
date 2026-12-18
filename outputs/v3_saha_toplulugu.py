"""Average complete V3 curves from fits omitting a training soil or site."""
from functools import lru_cache

import numpy as np
import pandas as pd
from sklearn.isotonic import isotonic_regression
from threadpoolctl import threadpool_limits

from ince_iki_elek_kalibrasyon import baseline
from saha_ve_egri_deneyi import SITE, folds
from v3_knn_esit_karisim import COLS, labels, out
from gsd import DLOG, emd


@lru_cache(maxsize=None)
def predict(ids, hold, src, dst):
    assert set(ids).isdisjoint(hold)
    return baseline(ids, hold, src, dst).loc[list(hold), COLS].to_numpy()


def members(ids, hold, src, dst, by_site):
    groups = {}
    for soil in ids:
        groups.setdefault(SITE[soil] if by_site else soil, []).append(soil)
    ensemble, errors = [], []
    for omitted in groups.values():
        ref = tuple(sorted(set(ids) - set(omitted)))
        held = tuple(sorted(omitted))
        joined = tuple(sorted(set(held) | set(hold))) if src == dst else held
        fitted = predict(ref, joined, src, src)
        where = {soil: i for i, soil in enumerate(joined)}
        errors.extend(labels.loc[list(held), COLS].to_numpy() - fitted[[where[s] for s in held]])
        if src == dst:
            ensemble.append(fitted[[where[s] for s in hold]])
        else:
            ensemble.append(predict(ref, hold, src, dst))
    assert len(errors) == len(ids)
    return np.stack(ensemble), np.asarray(errors)


def adjust(base, errors):
    # Learn the median signed residual from inner out-of-fold predictions.
    shift = np.median(errors[:, :-2], axis=0) / 2
    result = base.copy()
    result[:, :-2] = [isotonic_regression(row[:-2] + shift, sample_weight=DLOG[:-1],
                                          y_min=0, y_max=row[-2]) for row in base]
    return result


def main():
    saved = pd.read_csv(out / "tekrar_cekimi_genel_emd.csv").query("model == 'mevcut'")
    saved = saved.set_index(["exam", "sample_id"], verify_integrity=True)
    rows = []
    previous = None
    for exam, hold, ids, src, dst in folds():
        if exam != previous:
            print(exam, flush=True)
            previous = exam
        hold, ids = tuple(sorted(hold)), tuple(sorted(ids))
        archived = saved.loc[[(exam, s) for s in hold]]
        base = archived[COLS].to_numpy()
        y = labels.loc[list(hold), COLS].to_numpy()
        np.testing.assert_allclose(emd(y, base), archived.emd, atol=1e-7, rtol=0)
        curves, errors = members(ids, hold, src, dst, by_site=exam == "saha")
        options = {"referans": base, "topluluk_ortalama": curves.mean(axis=0),
                   "topluluk_ortanca": np.median(curves, axis=0), "artik_ortancasi": adjust(base, errors)}
        for name, pred in options.items():
            assert np.isfinite(pred).all() and (np.diff(pred, axis=1) >= -1e-8).all()
            assert pred.min() >= 0 and (pred[:, -1] == 100).all()
            for soil, score, curve in zip(hold, emd(y, pred), pred):
                rows.append(dict(exam=exam, sample_id=soil, model=name, emd=score,
                                 kazanc=saved.at[(exam, soil), "emd"] - score, **dict(zip(COLS, curve))))
    results = pd.DataFrame(rows)
    assert len(results) == 380 and not results.duplicated(["exam", "sample_id", "model"]).any()
    results.to_csv(out / "v3_saha_toplulugu_sonuclar.csv", index=False, float_format="%.9f")
    print(results.groupby(["exam", "model"]).emd.mean().unstack().T.round(4).to_string())


if __name__ == "__main__":
    with threadpool_limits(1):
        main()
