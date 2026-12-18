"""Downweight texture measurements that vary between photos of the same soil."""
import numpy as np
import pandas as pd
from sklearn.cross_decomposition import PLSRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from ince_iki_elek_kalibrasyon import AREAS, AREA_COLS
from saha_ve_egri_deneyi import SITE, folds
from tekrar_cekimi_genel_emd import corrected, factor_for
from v3_knn_esit_karisim import COLS, cache, keys, labels, original, out, published, training, work
from gsd import curve_to_logq, emd, logq_to_curve


def fit_curves(refs, query, y, weighted):
    predicted = []
    for fields in published.feature_sets(keys).values():
        x = refs.groupby("sample_id")[fields].mean().loc[y.index]
        q = query.groupby("sample_id")[fields].mean()
        scaler = StandardScaler().fit(x)
        x_std = np.clip(scaler.transform(x), -published.CLIP_Z, published.CLIP_Z)
        q_std = np.clip(scaler.transform(q), -published.CLIP_Z, published.CLIP_Z)
        weights = np.ones(len(fields))
        if weighted:
            repeats = refs[refs.aug.eq(0)].groupby("sample_id")[fields].var()
            within = repeats.mean().fillna(0).to_numpy()
            between = scaler.var_
            total = between + within
            reliability = np.divide(between, total, out=np.zeros_like(between), where=total > 0)
            weights = np.sqrt(reliability)
        target_mean = y.mean(axis=0)
        fit = PLSRegression(n_components=1, scale=False).fit(x_std * weights, y - target_mean)
        predicted.append(fit.predict(q_std * weights) + target_mean.to_numpy())
    curves = logq_to_curve(np.mean(predicted, axis=0))
    return pd.DataFrame(curves, index=q.index, columns=COLS)


def main():
    saved = pd.read_csv(out / "tekrar_cekimi_genel_emd.csv").query("model == 'mevcut'")
    saved = saved.set_index(["exam", "sample_id"], verify_integrity=True)
    records = []
    for exam, hold, ids, src, dst in folds():
        assert set(ids).isdisjoint(hold)
        if exam == "saha":
            assert {SITE[s] for s in ids}.isdisjoint(SITE[s] for s in hold)
        fit = training[training.sample_id.isin(ids)]
        query = original[original.sample_id.isin(hold)]
        a, b = AREAS, AREAS
        if src:
            fit, query = fit[fit.phone.eq(src)], query[query.phone.eq(dst)]
            a, b = a[a.phone.eq(src)], b[b.phone.eq(dst)]
        ref = a.groupby("sample_id")[AREA_COLS].mean().loc[list(ids)]
        obs = b.groupby("sample_id")[AREA_COLS].mean().loc[list(hold)]
        factor = factor_for(ref)
        y = pd.DataFrame(curve_to_logq(labels.loc[list(ids), COLS].to_numpy()), index=ids)
        reference = fit_curves(fit, query, y, False)
        weighted = fit_curves(fit, query, y, True)
        for soil in hold:
            base = corrected(reference.loc[soil], obs.loc[soil], ref, factor, 100.)
            new = corrected(weighted.loc[soil], obs.loc[soil], ref, factor, 100.)
            old = saved.loc[(exam, soil)]
            np.testing.assert_allclose(base, old[COLS].to_numpy(float), atol=1e-7, rtol=0)
            for name, curve in [("referans", base), ("tekrar_agirlikli", new), ("yari", (base + new) / 2)]:
                assert np.isfinite(curve).all() and (np.diff(curve) >= -1e-8).all() and curve[-1] == 100
                score = emd(labels.loc[soil], curve)[0]
                records.append(dict(exam=exam, sample_id=soil, model=name, emd=score,
                                    kazanc=old.emd - score, **dict(zip(COLS, curve))))
    results = pd.DataFrame(records)
    assert len(results) == 285 and not results.duplicated(["exam", "sample_id", "model"]).any()
    results.to_csv(out / "v3_tekrar_agirlikli_sonuclar.csv", index=False, float_format="%.9f")
    print(results.groupby(["exam", "model"]).emd.mean().unstack().round(4).to_string())


def write_submission():
    template = pd.read_csv(work / "soil-data/sample_submission.csv", index_col="sample_id")
    base = pd.read_csv(out / "submission_v3_63mm_kontrollu.csv", index_col="sample_id")
    areas = pd.read_csv(out / "maske_elek_alanlari.csv")
    images = cache.query("split == 'test' and aug == 0")
    test_areas = areas.query("split == 'test'")
    assert set(images.file) == set(test_areas.file)
    assert template.index.equals(base.index) and list(template) == list(base) == COLS
    assert set(template.index) == set(images.sample_id)
    ref = AREAS.groupby("sample_id")[AREA_COLS].mean().loc[labels.index]
    obs = test_areas.groupby("sample_id")[AREA_COLS].mean().loc[base.index]
    factor = factor_for(ref)
    target = pd.DataFrame(curve_to_logq(labels.to_numpy()), index=labels.index)
    raw = fit_curves(training, images, target, True)
    weighted = np.stack([corrected(raw.loc[s], obs.loc[s], ref, factor, base.at[s, "63"]) for s in base.index])
    result = pd.DataFrame((base.to_numpy() + weighted) / 2, index=base.index, columns=COLS)
    dest = out / "submission_v3_tekrar_agirlikli_yari.csv"
    result.to_csv(dest, float_format="%.6f")
    saved = pd.read_csv(dest, index_col="sample_id")
    assert saved.index.equals(template.index) and list(saved) == COLS
    assert np.isfinite(saved).all().all() and saved.ge(0).all().all() and saved.le(100).all().all()
    assert (np.diff(saved, axis=1) >= 0).all()
    pd.testing.assert_frame_equal(saved[["63", "200"]], base[["63", "200"]])


if __name__ == "__main__":
    with threadpool_limits(1):
        main()
        write_submission()
