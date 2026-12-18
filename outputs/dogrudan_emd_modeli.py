"""Estimate the full cumulative curve with regularized, robust regression."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.isotonic import isotonic_regression
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from saha_ve_egri_deneyi import SITE, folds
from v3_knn_esit_karisim import COLS, keys, labels, original, out, training
from gsd import DLOG, emd

SIEVES = COLS[:-1]
AREAS = ["a_0.63", "a_2", "a_6.3", "a_20", "a_63"]


def estimate(x, y, q):
    """Smoothed absolute percentage-point loss plus an L2 coefficient penalty."""
    n, p = x.shape
    ridge = Ridge(alpha=n / 3).fit(x, y)
    design = np.column_stack([np.ones(n), x])
    query = np.column_stack([np.ones(len(q)), q])
    start = np.vstack([ridge.intercept_, ridge.coef_.T])
    penalty = 1 / 3
    smooth = 0.12

    def objective(params):
        coeff = params.reshape(p + 1, len(SIEVES))
        residual = design @ coeff - y
        magnitude = np.hypot(residual, smooth)
        loss = (magnitude @ DLOG).mean()
        gradient = design.T @ ((residual / magnitude) * DLOG) / n
        loss += penalty / 2 * (coeff[1:] ** 2 @ DLOG).sum()
        gradient[1:] += penalty * coeff[1:] * DLOG
        return loss, gradient.ravel()

    fit = minimize(objective, start.ravel(), jac=True, method="L-BFGS-B",
                   options={"maxiter": 300, "ftol": 1e-11, "gtol": 1e-6})
    if not fit.success:
        raise RuntimeError(fit.message)
    return ridge.predict(q), query @ fit.x.reshape(p + 1, len(SIEVES))


def aggregate(photos, area):
    texture = photos.groupby("sample_id")[keys].mean()
    surface = area.groupby("sample_id")[AREAS].mean()
    # Damp the leverage of a single very large visible stone.
    return texture.join(np.sqrt(surface), validate="one_to_one")


def candidates(train, query, y):
    models = {}
    for kind, fields in [("doku", keys), ("doku_alan", keys + AREAS)]:
        scaler = StandardScaler().fit(train[fields])
        x = np.clip(scaler.transform(train[fields]), -3.5, 3.5)
        q = np.clip(scaler.transform(query[fields]), -3.5, 3.5)
        ridge, robust = estimate(x, y[SIEVES].to_numpy() / 25, q)
        for method, values in [("ridge", ridge), ("emd", robust)]:
            valid = [np.r_[isotonic_regression(row, sample_weight=DLOG, y_min=0, y_max=100), 100.]
                     for row in values * 25]
            models[f"{method}_{kind}"] = np.array(valid)
    return models


def main():
    area = pd.read_csv(out / "maske_elek_alanlari.csv")
    saved = pd.read_csv(out / "tekrar_cekimi_genel_emd.csv").query("model == 'mevcut'")
    saved = saved.set_index(["exam", "sample_id"], verify_integrity=True)
    rows = []
    for exam, hold, ids, src, dst in folds():
        assert set(hold).isdisjoint(ids)
        if exam == "saha":
            assert {SITE[s] for s in hold}.isdisjoint(SITE[s] for s in ids)
        ref, obs = training, original
        ref_area, obs_area = area, area
        if src:
            ref, obs = ref[ref.phone.eq(src)], obs[obs.phone.eq(dst)]
            ref_area, obs_area = area[area.phone.eq(src)], area[area.phone.eq(dst)]
        x = aggregate(ref[ref.sample_id.isin(ids)], ref_area[ref_area.sample_id.isin(ids)]).loc[list(ids)]
        q = aggregate(obs[obs.sample_id.isin(hold)], obs_area[obs_area.sample_id.isin(hold)]).loc[list(hold)]
        models = candidates(x, q, labels.loc[list(ids)])
        archived = saved.loc[[(exam, s) for s in hold]]
        current = archived[COLS].to_numpy()
        y = labels.loc[hold, COLS].to_numpy()
        np.testing.assert_allclose(emd(y, current), archived.emd, atol=1e-7, rtol=0)
        models.update({f"{name}_yari": (values + current) / 2 for name, values in models.items()})
        for name, curves in {"referans": current, **models}.items():
            assert np.isfinite(curves).all() and (np.diff(curves, axis=1) >= -1e-8).all()
            assert curves.min() >= 0 and (curves[:, -1] == 100).all()
            for soil, curve, error in zip(hold, curves, emd(y, curves)):
                rows.append(dict(exam=exam, sample_id=soil, model=name, emd=error,
                                 kazanc=saved.at[(exam, soil), "emd"] - error, **dict(zip(COLS, curve))))
    results = pd.DataFrame(rows)
    assert len(results) == 95 * 9 and not results.duplicated(["exam", "sample_id", "model"]).any()
    results.to_csv(out / "dogrudan_emd_sonuclar.csv", index=False, float_format="%.9f")
    print(results.groupby(["exam", "model"]).emd.mean().unstack().T.round(4).to_string())


if __name__ == "__main__":
    with threadpool_limits(1):
        main()
