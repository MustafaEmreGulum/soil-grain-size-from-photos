"""Altı gönderinin yerel seçimi ve 2 mm altındaki koşullu dağılım deneyi."""
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor

from saha_ve_egri_deneyi import folds
from v3_knn_esit_karisim import COLS, keys, labels, original, out
from gsd import emd

FINE = COLS[:COLS.index("2")]


def compare_submissions():
    mid = pd.read_csv(out / "orta_elek_kismi_sonuclar.csv").query("exam == '24'")
    mid = mid.pivot(index="sample_id", columns="model", values="emd")
    scores = mid[["tam", "aralik", "yari"]].rename(columns={
        "tam": "tam_yuzey_2_6_3_20mm", "aralik": "orta_elek_aralik", "yari": "orta_elek_yari"})
    fine = pd.read_csv(out / "ince_paya_2mm_sonuclar.csv").query("exam == 'toprak'")
    photos = pd.read_csv(out / "tekrar_cekimi_genel_emd.csv").query("exam == 'toprak'")
    photo_scores = photos.pivot(index="sample_id", columns="model", values="emd")
    scores = scores.join(fine.set_index("sample_id").emd.rename("ince_pay_2mm"))
    scores = scores.join(photo_scores[["mevcut", "iki_elek_ortalamasi"]].rename(columns={
        "mevcut": "63mm_kontrollu", "iki_elek_ortalamasi": "iki_elek_cekim_ortalamasi"}))
    assert scores.shape == (24, 6) and set(scores.index) == set(labels.index)
    assert np.isfinite(scores.to_numpy()).all()
    ranks = scores.mean().sort_values().rename("yerel_emd").to_frame()
    ranks["yerel_sira"] = np.arange(1, len(ranks) + 1)
    omit_ranks = scores.apply(lambda row: (scores.sum() - row).rank(), axis=1)
    ranks["tek_toprak_cikinca_ilk_iki_sayisi"] = omit_ranks.le(2).sum()
    # Kaggle puanları ekran görüntüsünden. Yerel sıralama hesaplandıktan sonra eklenir.
    kaggle = {"63mm_kontrollu": (33.85350, 60.39651), "ince_pay_2mm": (33.85350, 60.58807),
              "iki_elek_cekim_ortalamasi": (33.90673, 60.24668), "orta_elek_yari": (35.73986, 59.31869),
              "orta_elek_aralik": (35.63420, 62.86339), "tam_yuzey_2_6_3_20mm": (37.68440, 61.29986)}
    ranks = ranks.join(pd.DataFrame.from_dict(kaggle, orient="index", columns=["public", "private"]))
    ranks.to_csv(out / "final_alti_gonderim_secimi.csv", index_label="model", float_format="%.8f")
    print(ranks.round(4).to_string())


def compare_fine_shapes():
    base = pd.read_csv(out / "tekrar_cekimi_genel_emd.csv").query("model == 'mevcut'")
    base = base.set_index(["exam", "sample_id"], verify_integrity=True)
    # Her toprağa tek oy. Telefon sınavında özetler yalnız ilgili kamera çekimlerinden gelir.
    features = {None: original.groupby("sample_id")[keys].median()}
    for phone, group in original.groupby("phone"):
        features[phone] = group.groupby("sample_id")[keys].median()
    rows = []
    for exam, hold, ids, src, dst in folds():
        assert set(ids).isdisjoint(hold)
        y = labels.loc[ids]
        y = y[y["2"] > 0]
        shape = y[FINE].div(y["2"], axis=0)
        forest = ExtraTreesRegressor(n_estimators=128, min_samples_leaf=2, random_state=42, n_jobs=1)
        forest.fit(features[src].loc[y.index], shape)
        predicted = forest.predict(features[dst].loc[hold])
        for i, soil in enumerate(hold):
            saved = base.loc[(exam, soil)]
            ref = saved[COLS].to_numpy(float)
            truth = labels.loc[soil, COLS].to_numpy()
            assert abs(emd(truth, ref)[0] - saved.emd) < 1e-7
            for name, ratios in [("referans", None), ("ortanca_yari", shape.median().to_numpy()),
                                 ("agac_yari", predicted[i])]:
                curve = ref.copy()
                if ratios is not None:
                    curve[:len(FINE)] = (ref[:len(FINE)] + ref[len(FINE)] * ratios) / 2
                assert np.isfinite(curve).all() and (np.diff(curve) >= -1e-8).all()
                assert curve[0] >= 0 and curve[-1] == 100
                score = emd(truth, curve)[0]
                rows.append(dict(exam=exam, sample_id=soil, model=name, emd=score,
                                 kazanc=saved.emd-score, **dict(zip(COLS, curve))))
    result = pd.DataFrame(rows)
    for _, group in result.groupby("model"):
        assert group.set_index(["exam", "sample_id"], verify_integrity=True).index.sort_values().equals(
            base.index.sort_values())
    result.to_csv(out / "ince_agac_sakli_sonuclar.csv", index=False, float_format="%.9f")
    print(result.groupby(["exam", "model"]).emd.mean().unstack().round(4))
    gain = result.query("exam == 'toprak' and model == 'agac_yari'").set_index("sample_id").kazanc
    print("wins, losses, median, worst leave-one-out gain:", (gain > 1e-7).sum(),
          (gain < -1e-7).sum(), gain.median(), ((gain.sum()-gain)/(len(gain)-1)).min())
    print("largest gains/losses:", gain.nlargest(3).to_dict(), gain.nsmallest(3).to_dict())


if __name__ == "__main__":
    compare_submissions()
    compare_fine_shapes()
