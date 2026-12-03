"""Altı yarışma gönderisinin saklı sınamalardaki sırasını private sonuçla karşılaştır."""
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from coklu_elek_deneyi import AREA, OUT, area_updates, bounds
from orta_elek_kismi_duzeltme import alternatives, check
from saha_ve_egri_deneyi import SITE, folds
from v3_knn_esit_karisim import COLS, labels, original, predict, training
from gsd import emd

MID = {"tam": "tam_yuzey_2_6_3_20mm", "aralik": "orta_elek_aralik", "yari": "orta_elek_yari"}
PHOTO = {"mevcut": "63mm_kontrollu", "iki_elek_ortalamasi": "iki_elek_cekim_ortalamasi"}
KEY = ["exam", "sample_id"]


def missing_site_scores():
    photos = pd.read_csv(OUT / "maske_elek_alanlari.csv").query("split == 'train'")
    area = photos.groupby("sample_id")[["a_" + s for s in AREA]].mean()
    archived = pd.read_csv(OUT / "saha_ve_egri_sonuclar.csv").query(
        "exam == 'saha' and model == 'referans'").set_index("sample_id", verify_integrity=True)
    records = []
    for exam, hold, ids, _, _ in folds():
        if exam != "saha":
            continue
        assert {SITE[s] for s in ids}.isdisjoint(SITE[s] for s in hold)
        train = training[training.sample_id.isin(ids)]
        query = original[original.sample_id.isin(hold)]
        raw = predict(train, query)["v3"]
        ref = area.loc[ids]
        for sample in hold:
            values = area_updates(ref, area.loc[sample], labels.loc[ids])
            base = bounds(raw.loc[sample, COLS].to_numpy(), {k:v for k,v in values.items() if k == "20"})
            full = bounds(base, {k:v for k,v in values.items() if k in ("2", "6.3")})
            curves = alternatives(base, full, ref, area.loc[sample])
            np.testing.assert_allclose(curves["aralik"], archived.loc[sample, COLS].to_numpy(float),
                                       atol=1e-7, rtol=0)
            for name in MID:
                check(curves[name], base)
                error = emd(labels.loc[sample, COLS], curves[name])[0]
                records.append((exam, sample, name, error))
    return pd.DataFrame(records, columns=KEY + ["model", "emd"])


def main():
    mid = pd.read_csv(OUT / "orta_elek_kismi_sonuclar.csv")
    mid = pd.concat([mid[mid.model.isin(MID)], missing_site_scores()], ignore_index=True)
    mid["exam"] = mid.exam.replace({"24": "toprak"})
    scores = mid.pivot(index=KEY, columns="model", values="emd").rename(columns=MID)
    photo = pd.read_csv(OUT / "tekrar_cekimi_genel_emd.csv")
    photo = photo[photo.model.isin(PHOTO)].pivot(index=KEY, columns="model", values="emd").rename(columns=PHOTO)
    fine = pd.read_csv(OUT / "ince_paya_2mm_sonuclar.csv").set_index(KEY, verify_integrity=True)
    scores = scores.join(photo, how="outer").join(fine.emd.rename("ince_pay_2mm"), how="outer")
    expected = {(exam, sample) for exam, hold, *_ in folds() for sample in hold}
    assert set(scores.index) == expected and scores.shape == (95, 6) and np.isfinite(scores).all().all()
    scores.to_csv(OUT / "final_sinama_toprak_emd.csv", float_format="%.9f")

    avg = scores.groupby(level="exam").mean().T
    local_ranks = avg.rank()
    archived = pd.read_csv(OUT / "final_alti_gonderim_secimi.csv", index_col="model").loc[avg.index]
    np.testing.assert_allclose(avg.toprak, archived.yerel_emd, atol=1e-7, rtol=0)
    np.testing.assert_array_equal(local_ranks.toprak, archived.yerel_sira)
    private_rank = archived.private.rank()
    summary = pd.concat([avg.add_suffix("_emd"), local_ranks.add_suffix("_sira"),
                         archived.private, private_rank.rename("private_sira")], axis=1)
    summary.sort_values("private_sira").to_csv(OUT / "final_sinama_siralari.csv", float_format="%.8f")
    print(local_ranks.assign(private=private_rank).sort_values("private").to_string())
    print("Spearman", local_ranks.corrwith(private_rank).round(3).to_dict())
    for exam, group in scores.groupby(level="exam"):
        removed = group.apply(lambda row: (group.sum()-row).rank(), axis=1)
        print(exam, "ilk iki", avg[exam].nsmallest(2).to_dict(),
              "yari ilk iki / bir toprak cikarilinca", (removed["orta_elek_yari"] <= 2).sum(), "/", len(group))


if __name__ == "__main__":
    with threadpool_limits(1):
        main()
