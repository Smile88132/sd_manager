#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UGES SD Kontrol — KKP CANLI SAP GUI VA01 Ana Otomasyon & Eksiklik Günlüğü Çözücü (ASLA KAYDETMEZ!)
==================================================================================================
Çalışma Sırası:
1. ÖNCE BAŞLIK:
   - /nVA01 Organizasyon Ekranı (Tür, Satış Org, Dağıtım Knl, Bölüm, Satış Bürosu, Satış Grubu) -> Enter
   - Sipariş Veren & Malı Teslim Alan (kod veya F4 'Ad' araması) -> Enter
   - Genel Bakış Başlık Alanları (SAS No, SAS Trh, İstenen Tsl.Trh, Belge PB, Sözleşme Bşl/Bitiş, Ödeme Koşulu, Incoterms, Sipariş Nedeni) -> Enter
   - Kalemlere geçmeden ÖNCE Menü 'Düzenle -> Eksiklik günlüğü (Ctrl+F8)' açılır;
     'Verileri tamamla' ile tüm başlık eksikleri (Son Kullanıcı Müşt., Aselsan sözleşme no, S.Ö. CRM Belge No,
     Fatura tipi, Orjinal sözleşme tutarı, Sözleşme başlangıcı, Sözleşme bitiş trh., Szl.imza tarihi vb.) tamamlanır ve Genel Bakış'a dönülür.
2. EN SON KALEMLER:
   - Kalemler tek tek boş satır bulunarak girilir; Kullanılabilirlik Kontrolü (ATP / SAPLATPC) ekranları çok kademeli geçilir;
     aynı satıra Birim Fiyat, PB ve PYP Öğesi yazılır.
3. Son Eksiklik Günlüğü (Ctrl+F8) kontrolü yapılır ve KESİNLİKLE KAYDETMEDEN açık bırakılır!
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from va01_helpers import (  # noqa: E402
    TELEMETRY,
    collect_controls,
    dismiss_popups_and_atp,
    ensure_va01_item_table,
    extract_kunnr_or_name,
    find_first,
    find_next_empty_item_row,
    format_sap_dec,
    get_or_open_session,
    locate_entered_item_row,
    log,
    make_result,
    norm_compare,
    read_stdin_json,
    resolve_customer_via_f4,
    return_to_va01_overview,
    set_if_exists,
    set_table_cell,
    status_text,
    status_type,
    write_control_value,
)


def _is_on_incompletion_screen(session) -> bool:
    try:
        title0 = norm_compare(str(getattr(session.findById("wnd[0]"), "Text", "") or ""))
        return "EKSIKLIK" in title0 or "INCOMPLET" in title0
    except Exception:
        return False


def open_incompletion_log(session, etiket: str = "Eksiklik Günlüğü") -> bool:
    """
    VA01'de 'Düzenle -> Eksiklik günlüğü (Ctrl+F8)' ekranını =AUFB kullanmadan (V0104 hatası üretmeden)
    doğrudan üst menüden veya Ctrl+F8 (VKey 32) kısayoluyla açar.
    Dönüş: Eksiklik günlüğü ekranı açıldıysa True, 'Belge tamamlandı' (eksik yok) ise False.
    """
    if _is_on_incompletion_screen(session):
        return True

    # Durum çubuğunda önceki bir E/W kilidi varsa temizle
    if status_type(session) in ("E", "W"):
        try:
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.25)
        except Exception:
            pass

    opened_action = ""

    # 1. Yöntem: Üst Menü 'Düzenle' (mbar/menu[1]) -> 'Eksiklik günlüğü'
    try:
        mbar = session.findById("wnd[0]/mbar")
        m_cnt = int(getattr(mbar.Children, "Count", 0))
        # Önce menu[1] (Düzenle), bulamazsa diğer menüleri tara
        menu_order = [1] + [i for i in range(m_cnt) if i != 1]
        for m_idx in menu_order:
            if m_idx >= m_cnt:
                continue
            top_menu = mbar.Children(m_idx)
            sub_cnt = int(getattr(top_menu.Children, "Count", 0))
            for s_idx in range(sub_cnt):
                sub_item = top_menu.Children(s_idx)
                stxt = norm_compare(str(getattr(sub_item, "Text", "") or ""))
                if "EKSIKLIK" in stxt or "INCOMPLET" in stxt:
                    if getattr(sub_item, "Changeable", True):
                        sub_item.select()
                        opened_action = str(getattr(sub_item, "Id", "") or "mbar/Düzenle/Eksiklik günlüğü")
                        time.sleep(0.45)
                        break
            if opened_action:
                break
    except Exception:
        pass

    # 2. Yöntem: Ctrl+F8 (SAP GUI VKey 32 = Eksiklik günlüğü kısayolu)
    if not opened_action and not _is_on_incompletion_screen(session):
        try:
            session.findById("wnd[0]").sendVKey(32)
            opened_action = "Ctrl+F8 (sendVKey 32)"
            time.sleep(0.45)
        except Exception:
            pass

    dismiss_popups_and_atp(session, max_steps=5, adim=f"{etiket} ({opened_action or 'Ctrl+F8'})")

    if status_type(session) == "E":
        # V0104 vb. oluşursa Enter ile kilidi kaldır ki VA01 ekranı kilitli kalmasın
        TELEMETRY.record_sbar(session, f"{etiket} Menü Uyarı")
        try:
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.25)
        except Exception:
            pass
        return False

    sbar_norm = norm_compare(status_text(session))
    if any(k in sbar_norm for k in ("BELGE TAMAM", "EKSIKLIK YOK", "DOCUMENT IS COMPLETE", "NO INCOMPLET")):
        TELEMETRY.eksiklik_kontrol_edildi = True
        return False

    if _is_on_incompletion_screen(session):
        TELEMETRY.eksiklik_kontrol_edildi = True
        return True

    return False


def _read_incompletion_rows(session) -> tuple[list[dict], object | None, str]:
    """
    KKP CANLI 'Yarat Standart Satış: Eksiklik günlüğü' ekranındaki tabloyu ('Kalem' | 'Kısa tanım' | 'Eksik veriler') okur.
    """
    rows: list[dict] = []
    if not _is_on_incompletion_screen(session):
        return rows, None, ""

    try:
        w0_usr = session.findById("wnd[0]/usr")
    except Exception:
        return rows, None, ""

    ctrls = collect_controls(w0_usr, max_depth=6)

    # 1) GuiTableControl (KKP CANLI standart Eksiklik günlüğü tablosu)
    for c in ctrls:
        try:
            if str(getattr(c, "Type", "") or "") != "GuiTableControl":
                continue
            cid = str(getattr(c, "Id", "") or "")
            if "ERF_AUFTRAG" in cid.upper():
                continue

            vis_rows = int(getattr(c, "VisibleRowCount", 0) or 0)
            col_cnt = int(getattr(c.Columns, "Count", 0) or 0)
            for r in range(min(vis_rows, 40)):
                col_cells: list[tuple[int, str, str]] = []
                for col_i in range(col_cnt):
                    try:
                        cell = c.GetCell(r, col_i)
                        cn = str(getattr(cell, "Name", "") or "")
                        ct = str(getattr(cell, "Text", "") or "").strip()
                        col_cells.append((col_i, cn, ct))
                    except Exception:
                        continue

                non_empty = [(i, cn, ct) for i, cn, ct in col_cells if ct and ct.strip("0 ") != ""]
                if not non_empty:
                    continue

                kalem_val = ""
                kisa_tanim = ""
                eksik_veri = ""
                teknik_val = ""

                for col_i, cn, ct in col_cells:
                    if not ct:
                        continue
                    cnu = cn.upper()
                    if "POSNR" in cnu or col_i == 0:
                        if ct.strip("0 ") != "":
                            kalem_val = ct
                    elif any(k in cnu for k in ("FDNAM", "FNAME")):
                        teknik_val = ct
                    elif col_i == 1 and not kisa_tanim:
                        kisa_tanim = ct
                    elif col_i >= 2 and not eksik_veri:
                        eksik_veri = ct

                if not eksik_veri and not kisa_tanim:
                    eksik_veri = " | ".join(ct for _, _, ct in non_empty)

                birlesik_tanim = f"{kisa_tanim} - {eksik_veri}" if (kisa_tanim and eksik_veri) else (eksik_veri or kisa_tanim)
                rows.append({
                    "satir": r,
                    "kalemNo": kalem_val or "Başlık",
                    "kalem": kalem_val or "Başlık",
                    "kisaTanim": kisa_tanim,
                    "eksikVeri": eksik_veri,
                    "alanTanimi": birlesik_tanim,
                    "teknikAlan": teknik_val,
                    "detay": " | ".join(ct for _, _, ct in col_cells if ct),
                })
            return rows, c, "table"
        except Exception:
            continue

    # 2) GuiGridView (ALV düzeni yedek desteği)
    for c in ctrls:
        try:
            if str(getattr(c, "Type", "") or "") == "GuiGridView":
                rc = int(getattr(c, "RowCount", 0) or 0)
                raw_cols = str(getattr(c, "ColumnOrder", "") or "")
                cols = [col.strip() for col in raw_cols.replace(";", "\t").split("\t") if col.strip()]
                for r in range(min(rc, 40)):
                    vals = []
                    kalem_val = ""
                    teknik_val = ""
                    tanim_parcalari = []
                    for col in cols:
                        try:
                            v = str(c.GetCellValue(r, col) or "").strip()
                        except Exception:
                            v = ""
                        if not v:
                            continue
                        vals.append(v)
                        cu = col.upper()
                        if "POSNR" in cu:
                            if v.strip("0 ") != "":
                                kalem_val = v
                        elif "FDNAM" in cu or "FNAME" in cu:
                            teknik_val = v
                        else:
                            tanim_parcalari.append(v)
                    if vals:
                        tanim = " - ".join(tanim_parcalari) or " | ".join(vals)
                        rows.append({
                            "satir": r,
                            "kalemNo": kalem_val or "Başlık",
                            "kalem": kalem_val or "Başlık",
                            "alanTanimi": tanim,
                            "teknikAlan": teknik_val,
                            "detay": " | ".join(vals),
                        })
                return rows, c, "grid"
        except Exception:
            continue

    return rows, None, ""


def _press_verileri_tamamla(session, cur_ctrl, cur_kind: str, row_idx: int) -> bool:
    """Eksiklik günlüğünde hedef satırı seçip 'Verileri tamamla' butonuna (veya F2) basar."""
    try:
        if cur_kind == "table":
            vis_rows = int(getattr(cur_ctrl, "VisibleRowCount", 15) or 15)
            for rr in range(min(vis_rows, 25)):
                try:
                    cur_ctrl.GetAbsoluteRow(rr).Selected = (rr == row_idx)
                except Exception:
                    continue
            for focus_col in (2, 1, 0):
                try:
                    cur_ctrl.GetCell(row_idx, focus_col).setFocus()
                    break
                except Exception:
                    continue

            # Uygulama araç çubuğundaki 'Verileri tamamla' butonunu metninden bul (KKP CANLI 4. buton)
            try:
                tbar1 = session.findById("wnd[0]/tbar[1]")
                for b_idx in range(int(getattr(tbar1.Children, "Count", 0))):
                    btn = tbar1.Children(b_idx)
                    lbl = norm_compare(f"{getattr(btn, 'Text', '')} {getattr(btn, 'Tooltip', '')}")
                    if any(k in lbl for k in ("VERILERI TAMAMLA", "TAMAMLA", "COMPLETE")):
                        btn.press()
                        time.sleep(0.45)
                        return True
            except Exception:
                pass

            session.findById("wnd[0]").sendVKey(2)
            time.sleep(0.45)
            return True

        if cur_kind == "grid":
            cur_ctrl.currentCellRow = row_idx
            cur_ctrl.selectedRows = str(row_idx)
            try:
                cur_ctrl.doubleClickCurrentCell()
            except Exception:
                session.findById("wnd[0]").sendVKey(2)
            time.sleep(0.45)
            return True
    except Exception:
        pass
    return False


def _calc_items_total(kalemler: list[dict]) -> str:
    total = 0.0
    for k in kalemler:
        try:
            m = float(str(k.get("miktar") or "0").replace(".", "").replace(",", ".") if "," in str(k.get("miktar") or "") else str(k.get("miktar") or "0"))
            f = float(str(k.get("birimFiyat") or "0").replace(".", "").replace(",", ".") if "," in str(k.get("birimFiyat") or "") else str(k.get("birimFiyat") or "0"))
            total += m * f
        except Exception:
            continue
    if total <= 0:
        return ""
    return format_sap_dec(f"{total:.2f}")


def _resolve_incompletion_value_and_fill(
    session,
    gf,
    hedef: dict,
    talep: dict,
    kalemler: list[dict],
    sv_code: str,
) -> tuple[bool, str]:
    """
    'Verileri tamamla' sonrası odaklanan SAP alanını (ASELSAN özel Z-alanları, Son Kullanıcı Müşt. F4 araması
    ve standart SAP alanları dahil) uygun değerle doldurur.
    """
    f_name = str(getattr(gf, "Name", "") or "").upper().strip() if gf is not None else str(hedef.get("teknikAlan") or "").upper()
    desc_norm = norm_compare(f"{hedef.get('kisaTanim', '')} {hedef.get('eksikVeri', '')} {hedef.get('alanTanimi', '')}")

    # İlgili kalemi bul (kalem eksikliği ise)
    target_item: dict = kalemler[0] if kalemler else {}
    kh = re.sub(r"\D+", "", str(hedef.get("kalem") or "")).lstrip("0")
    if kh and kalemler:
        for idx, k in enumerate(kalemler):
            kno = str(k.get("kalemNo") or "").strip().lstrip("0")
            if kno == kh or (kh.isdigit() and int(kh) in (idx + 1, (idx + 1) * 10)):
                target_item = k
                break

    # 1) SON KULLANICI MÜŞTERİ / MUHATAP ALANI (Kodu yaz veya F4 'Ad' aramasıyla bul!)
    is_partner_field = (
        "SON KULLANICI" in desc_norm
        or ("MUSTERI" in desc_norm and ("PARTNER" in f_name or "KUNNR" in f_name or "SON KULLANICI" in desc_norm))
        or "GVS_TC_DATA-REC-PARTNER" in f_name
    )
    if is_partner_field and gf is not None:
        raw_sk = str(talep.get("sonKullanici") or "").strip()
        raw_sv = str(talep.get("siparisVeren") or "").strip()
        sk_code, sk_name = extract_kunnr_or_name(raw_sk)
        if not sk_code:
            if not sk_name or norm_compare(sk_name) == norm_compare(raw_sv):
                sk_code = sv_code
            else:
                sk_code = resolve_customer_via_f4(session, str(getattr(gf, "Id", "")), sk_name) or sv_code
        if sk_code and write_control_value(gf, sk_code):
            return True, sk_code
        return False, ""

    # 2) ASELSAN KKP CANLI ÖZEL SÖZLEŞME / CRM / FATURA TİPİ BAŞLIK ALANLARI (Görsel 2'deki 8 Alan!)
    val = ""
    if "ASELSAN SOZLESME" in desc_norm or ("SOZLESME NO" in desc_norm and "CRM" not in desc_norm) or "SOZNO" in f_name:
        val = str(talep.get("aselsanSozlesmeNo") or talep.get("sasNo") or "SS").strip()
    elif "CRM" in desc_norm or "CRM" in f_name:
        val = str(talep.get("crmTeklifNo") or "").strip()
    elif "FATURA TIPI" in desc_norm or "FATTIP" in f_name or "FKART" in f_name:
        val = str(talep.get("faturaTipi") or "M").strip()
    elif "SOZLESME TUTAR" in desc_norm or "ORJINAL" in desc_norm or "ORIJINAL" in desc_norm or "TUTAR" in f_name:
        raw_tutar = format_sap_dec(str(talep.get("orijinalSozlesmeTutari") or ""))
        val = raw_tutar if raw_tutar else _calc_items_total(kalemler)
    elif "IMZA TARIH" in desc_norm or "IMZA" in f_name:
        val = str(talep.get("sozlesmeImzaTarihi") or talep.get("sozlesmeBaslangic") or talep.get("sasTarihi") or "").strip()
    elif "SOZLESME BASLANGIC" in desc_norm or "SOZLESME BSL" in desc_norm or "GUEBG" in f_name or "VBEGDAT" in f_name:
        val = str(talep.get("sozlesmeBaslangic") or talep.get("sozlesmeImzaTarihi") or talep.get("sasTarihi") or "").strip()
    elif "SOZLESME BITIS" in desc_norm or "SOZ BITIS" in desc_norm or "GUEEN" in f_name or "VENDDAT" in f_name:
        val = str(talep.get("sozlesmeBitis") or talep.get("sozlesmeTeslimTarihi") or talep.get("istenenTeslimTarihi") or "").strip()

    # 3) STANDART SAP BAŞLIK & KALEM ALANLARI
    elif "BSTKD" in f_name or "SAS NUM" in desc_norm:
        val = str(talep.get("sasNo") or talep.get("belgeNo") or "").strip()
    elif "BSTDK" in f_name or "SAS TARIH" in desc_norm:
        val = str(talep.get("sasTarihi") or talep.get("sozlesmeImzaTarihi") or "").strip()
    elif "KETDAT" in f_name or "ETDAT" in f_name or "TESLIM TARIH" in desc_norm:
        val = str(target_item.get("teslimTarihi") or talep.get("istenenTeslimTarihi") or "").strip()
    elif "ZTERM" in f_name or "ODEME KOSUL" in desc_norm:
        val = str(talep.get("odemeKosulu") or "0030").strip()
    elif "INCO1" in f_name:
        val = str(talep.get("inco1") or "CIF").strip()
    elif "INCO2" in f_name or "INCOTERM" in desc_norm:
        val = str(talep.get("inco2") or "ANKARA").strip()
    elif "WAERK" in f_name or "WAERS" in f_name or "PARA BIRIM" in desc_norm:
        val = str(target_item.get("paraBirimi") or talep.get("paraBirimi") or "TRY").strip()
    elif "AUGRU" in f_name or "SIPARIS NEDEN" in desc_norm:
        val = str(talep.get("siparisNedeni") or "001").strip()
    elif "WERKS" in f_name or "URETIM YERI" in desc_norm:
        uy = str(talep.get("uretimYeri") or "").strip()
        val = uy if uy and uy != "9999" else "5100"
    elif "VSTEL" in f_name or "SEVKIYAT NOKTA" in desc_norm:
        sn = str(target_item.get("sevkiyatNoktasi") or "").strip()
        val = sn if sn and sn != "9999" else "5100"
    elif "PS_PSP_PNR" in f_name or "PS_POSID" in f_name or "PYP" in desc_norm:
        val = str(target_item.get("pypOgesi") or "").strip()
    elif "KBETR" in f_name or "NETPR" in f_name or "FIYAT" in desc_norm:
        val = format_sap_dec(str(target_item.get("birimFiyat") or ""))

    if gf is not None and val and write_control_value(gf, val):
        return True, val
    return False, ""


def _advance_back_to_incompletion_log(session, adim_etiket: str) -> None:
    """
    'Verileri tamamla' ekranında alanı doldurduktan sonra:
    Önce tbar[1]'de 'Sonraki veri' (F5) butonu varsa ona basar; yoksa Enter ile doğrulayıp Eksiklik günlüğüne döner.
    """
    pressed_next = False
    try:
        tbar1 = session.findById("wnd[0]/tbar[1]")
        for b_idx in range(int(getattr(tbar1.Children, "Count", 0))):
            btn = tbar1.Children(b_idx)
            lbl = norm_compare(f"{getattr(btn, 'Text', '')} {getattr(btn, 'Tooltip', '')}")
            if any(k in lbl for k in ("SONRAKI", "NEXT DATA", "TAMAMLA")):
                btn.press()
                pressed_next = True
                time.sleep(0.45)
                break
    except Exception:
        pass

    if not pressed_next:
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.45)

    dismiss_popups_and_atp(session, max_steps=10, adim=adim_etiket)

    # Eğer Enter sonrası hâlâ alt ekrandaysak ve sbar 'Belge tamamlandı' demediyse F3 veya Ctrl+F8 ile günlüğe dön
    sbar_norm = norm_compare(status_text(session))
    if not _is_on_incompletion_screen(session) and "BELGE TAMAM" not in sbar_norm:
        open_incompletion_log(session, adim_etiket)


def inspect_and_resolve_incompletion_log(
    session,
    talep: dict,
    kalemler: list[dict],
    sv_code: str,
    doldurulan: list[str],
    uyarilar: list[str],
    scope: str = "all",
) -> None:
    """
    Düzenle -> Eksiklik günlüğü (Ctrl+F8) ekranını açıp eksik alanları 'Verileri tamamla' ile doldurur.
    scope='header' -> Kalemlere geçmeden ÖNCE tüm Başlık eksiklerini tamamlar.
    scope='all'    -> Kalemler girildikten SONRA kalan tüm eksikleri tamamlar.
    """
    etiket = "Başlık Eksiklik Günlüğü" if scope == "header" else "Eksiklik Günlüğü"
    try:
        has_log = open_incompletion_log(session, etiket)
        if not has_log:
            doldurulan.append(f"{etiket}=Tamam (Eksik Yok)")
            return_to_va01_overview(session)
            return

        ilk_rows, _, _ = _read_incompletion_rows(session)
        if not TELEMETRY.eksiklik_ilk or scope == "header":
            TELEMETRY.eksiklik_ilk = ilk_rows
        if not ilk_rows:
            return_to_va01_overview(session)
            return

        denenen_imzalar: set[str] = set()

        for _ in range(min(len(ilk_rows) + 4, 18)):
            if not _is_on_incompletion_screen(session):
                if not open_incompletion_log(session, etiket):
                    break

            cur_rows, cur_ctrl, cur_kind = _read_incompletion_rows(session)
            if not cur_rows or cur_ctrl is None:
                break

            hedef = None
            for r_item in cur_rows:
                kalem_digits = re.sub(r"\D+", "", str(r_item.get("kalem") or "")).lstrip("0")
                if scope == "header" and kalem_digits != "":
                    continue
                sig = f"{r_item.get('kalem')}|{r_item.get('alanTanimi')}"
                if sig not in denenen_imzalar:
                    denenen_imzalar.add(sig)
                    hedef = r_item
                    break

            if hedef is None:
                break

            row_idx = int(hedef.get("satir", 0))
            if not _press_verileri_tamamla(session, cur_ctrl, cur_kind, row_idx):
                break

            dismiss_popups_and_atp(session, max_steps=5, adim=f"{etiket} Alanına Geçiş")
            gf = getattr(session.ActiveWindow, "GuiFocus", None)
            f_name = str(getattr(gf, "Name", "") or "") if gf is not None else str(hedef.get("teknikAlan") or "")

            wrote, used_val = _resolve_incompletion_value_and_fill(session, gf, hedef, talep, kalemler, sv_code)
            if wrote:
                _advance_back_to_incompletion_log(session, f"{etiket} ({hedef.get('alanTanimi')})")
                if status_type(session) != "E":
                    TELEMETRY.eksiklik_giderilen.append({
                        "kalem": hedef.get("kalem"),
                        "alan": hedef.get("alanTanimi"),
                        "alanTanimi": hedef.get("alanTanimi"),
                        "teknikAlan": f_name,
                        "girilenDeger": used_val,
                        "yazilanDeger": used_val,
                    })
                    doldurulan.append(f"{hedef.get('alanTanimi')}={used_val}")
                else:
                    # Hatalı değer girildiyse alanı temizleyip F3 ile günlüğe geri dön
                    TELEMETRY.record_sbar(session, f"{etiket} Değer Hatası ({hedef.get('alanTanimi')})")
                    try:
                        session.findById("wnd[0]").sendVKey(12)
                        time.sleep(0.3)
                    except Exception:
                        pass
            else:
                # Değeri bilinmeyen alandan F3 ile Eksiklik günlüğüne geri dön
                try:
                    session.findById("wnd[0]").sendVKey(3)
                    time.sleep(0.35)
                except Exception:
                    pass

        # Son kalan eksikleri oku (yalnızca kalemler sonrası son kontrolde nihai listeyi yaz)
        if scope == "all":
            if _is_on_incompletion_screen(session) or open_incompletion_log(session, "Son Eksiklik Kontrolü"):
                son_rows, _, _ = _read_incompletion_rows(session)
                TELEMETRY.eksiklik_kalan = [{k: v for k, v in r.items() if k != "_sig"} for r in son_rows]
                if TELEMETRY.eksiklik_kalan:
                    ozet_str = ", ".join(f"{r.get('kalem')}: {r.get('alanTanimi')}" for r in TELEMETRY.eksiklik_kalan[:6])
                    uyarilar.append(f"SAP Eksiklik Günlüğünde {len(TELEMETRY.eksiklik_kalan)} alan kaldı: {ozet_str}")
                else:
                    TELEMETRY.eksiklik_kalan = []
            else:
                TELEMETRY.eksiklik_kalan = []

        return_to_va01_overview(session)
    except Exception as ex:
        log(f"WARN: {etiket} kontrolünde uyarı: {ex}")
        return_to_va01_overview(session)


def fill_va01(session, payload: dict) -> dict:
    talep = payload.get("talep") or {}
    kalemler = payload.get("kalemler") or []
    doldurulan: list[str] = []
    uyarilar: list[str] = []
    check_incompletion = bool(payload.get("checkIncompletionLog", True))

    try:
        session.findById("wnd[0]").maximize()
    except Exception:
        pass

    # =========================================================================
    # BÖLÜM 1 (ÖNCELİKLİ): ÖNCE TÜM BAŞLIK VERİLERİ + BAŞLIK EKSİKLİK GÜNLÜĞÜ!
    # =========================================================================
    session.findById("wnd[0]/tbar[0]/okcd").text = "/nVA01"
    session.findById("wnd[0]").sendVKey(0)
    time.sleep(0.5)
    TELEMETRY.record_sbar(session, "VA01 Açılışı")

    siparis_turu = talep.get("siparisTuru") or "ZSTD"
    satis_org = talep.get("satisOrganizasyonu") or "9990"
    dagitim = talep.get("dagitimKanali") or "10"
    bolum = talep.get("bolum") or "10"
    satis_burosu = talep.get("satisBurosu") or ""
    satis_grubu = talep.get("satisGrubu") or ""

    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-AUART"], siparis_turu):
        doldurulan.append(f"Tür={siparis_turu}")
    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-VKORG"], satis_org):
        doldurulan.append(f"Satış Org={satis_org}")
    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-VTWEG"], dagitim):
        doldurulan.append(f"Dağıtım Knl={dagitim}")
    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-SPART"], bolum):
        doldurulan.append(f"Bölüm={bolum}")
    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-VKBUR"], satis_burosu):
        doldurulan.append(f"Satış Bürosu={satis_burosu}")
    if set_if_exists(session, ["wnd[0]/usr/ctxtVBAK-VKGRP"], satis_grubu):
        doldurulan.append(f"Satış Grubu={satis_grubu}")

    session.findById("wnd[0]").sendVKey(0)
    time.sleep(0.6)
    dismiss_popups_and_atp(session, max_steps=6, adim="Organizasyon Ekranı Enter")

    if status_type(session) == "E":
        err_org = status_text(session)
        return make_result(session, False, f"VA01 organizasyon ekranı hatası: {err_org}", doldurulan, [err_org], "sap_org_error")

    # ── 1.2: Başlık Muhatapları (Sipariş Veren & Malı Teslim Alan) ──
    kuagv_ids = [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUAGV-KUNNR",
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtKUAGV-KUNNR",
    ]
    kuwev_ids = [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUWEV-KUNNR",
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtKUWEV-KUNNR",
    ]

    raw_sv = str(talep.get("siparisVeren") or "").strip()
    raw_ta = str(talep.get("maliTeslimAlan") or "").strip()
    sv_code, sv_name = extract_kunnr_or_name(raw_sv)
    ta_code, ta_name = extract_kunnr_or_name(raw_ta)

    kuagv_obj = find_first(session, kuagv_ids)
    if not sv_code and sv_name and kuagv_obj is not None:
        sv_code = resolve_customer_via_f4(session, kuagv_obj.Id, sv_name)
        if sv_code:
            doldurulan.append(f"Sipariş Veren (F4)={sv_code}")
        else:
            uyarilar.append(f"'{sv_name}' için F4 'Ad' aramasında müşteri kodu bulunamadı.")
    elif sv_code and set_if_exists(session, kuagv_ids, sv_code):
        doldurulan.append(f"Sipariş Veren={sv_code}")

    kuwev_obj = find_first(session, kuwev_ids)
    if not ta_code:
        if not ta_name or norm_compare(ta_name) == norm_compare(sv_name):
            ta_code = sv_code
        elif kuwev_obj is not None:
            ta_code = resolve_customer_via_f4(session, kuwev_obj.Id, ta_name)
            if ta_code:
                doldurulan.append(f"Malı Teslim Alan (F4)={ta_code}")

    if ta_code and set_if_exists(session, kuwev_ids, ta_code) and f"Malı Teslim Alan (F4)={ta_code}" not in doldurulan:
        doldurulan.append(f"Malı Teslim Alan={ta_code}")

    if sv_code:
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.55)
        dismiss_popups_and_atp(session, max_steps=10, adim="Başlık Muhatap Doğrulama")
        if status_type(session) == "E":
            err_msg = status_text(session)
            return make_result(session, False, f"VA01 muhatap hatası: {err_msg}", doldurulan, [err_msg], "sap_header_error")

    # ── 1.3: Genel Bakış Başlık & Satış Sekmesi Alanları ──
    sas_no = str(talep.get("sasNo") or "").strip()
    sas_tarihi = str(talep.get("sasTarihi") or "").strip()
    istenen_teslim = str(talep.get("istenenTeslimTarihi") or "").strip()
    para_birimi = str(talep.get("paraBirimi") or "").strip()
    soz_bas = str(talep.get("sozlesmeBaslangic") or "").strip()
    soz_bit = str(talep.get("sozlesmeBitis") or "").strip()
    odeme_kosulu = str(talep.get("odemeKosulu") or "").strip()
    inco1 = str(talep.get("inco1") or "").strip()
    inco2 = str(talep.get("inco2") or "").strip()
    siparis_nedeni = str(talep.get("siparisNedeni") or "").strip()

    if set_if_exists(session, ["wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/txtVBKD-BSTKD", "wnd[0]/usr/txtVBKD-BSTKD"], sas_no, ["VBKD-BSTKD"]):
        doldurulan.append(f"SAS No={sas_no}")
    if set_if_exists(session, ["wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBKD-BSTDK", "wnd[0]/usr/ctxtVBKD-BSTDK"], sas_tarihi, ["VBKD-BSTDK"]):
        doldurulan.append(f"SAS Trh={sas_tarihi}")

    set_if_exists(session, ["wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-PRGBZ"], "D", ["RV45A-PRGBZ"])
    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02/ssubSUBSCREEN_BODY:SAPMV45A:4401/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT",
    ], istenen_teslim, ["RV45A-KETDAT"]):
        doldurulan.append(f"İstenen Tsl.Trh={istenen_teslim}")

    if set_if_exists(session, [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBAK-WAERK",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBAK-WAERK",
    ], para_birimi, ["VBAK-WAERK"]):
        doldurulan.append(f"Belge PB={para_birimi}")

    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEBG",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVEDA-VBEGDAT",
    ], soz_bas, ["VBKD-GUEBG", "VEDA-VBEGDAT"]):
        doldurulan.append(f"Söz.Bşl={soz_bas}")

    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEEN",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVEDA-VENDDAT",
    ], soz_bit, ["VBKD-GUEEN", "VEDA-VENDDAT"]):
        doldurulan.append(f"Söz.Bitiş={soz_bit}")

    if odeme_kosulu and set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-ZTERM",
    ], odeme_kosulu, ["VBKD-ZTERM"]):
        doldurulan.append(f"Ödeme Koşulu={odeme_kosulu}")

    if inco1:
        set_if_exists(session, ["wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-INCO1"], inco1, ["VBKD-INCO1"])
    if inco2 and set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/txtVBKD-INCO2",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/txtVBKD-INCO2_L",
    ], inco2, ["VBKD-INCO2", "VBKD-INCO2_L"]):
        doldurulan.append(f"Incoterms={inco1} {inco2}".strip())

    if siparis_nedeni and set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/cmbVBAK-AUGRU",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBAK-AUGRU",
    ], siparis_nedeni, ["VBAK-AUGRU"]):
        doldurulan.append(f"Sip.Nedeni={siparis_nedeni}")

    if sv_code:
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.5)
        dismiss_popups_and_atp(session, max_steps=10, adim="Başlık Verileri Doğrulama")
        if status_type(session) == "E":
            err_hdr = status_text(session)
            return make_result(session, False, f"VA01 başlık verileri hatası: {err_hdr}", doldurulan, [err_hdr], "sap_header_error")

    # ── 1.4: KALEMLERE GEÇMEDEN ÖNCE BAŞLIK EKSİKLİK GÜNLÜĞÜ (Düzenle -> Eksiklik günlüğü / Ctrl+F8) ──
    # Son Kullanıcı Müşt., Aselsan sözleşme no, S.Ö. CRM Belge No, Fatura tipi, Orjinal sözleşme tutarı,
    # Sözleşme başlangıcı, Sözleşme bitiş trh., Szl.imza tarihi burada eksiksiz tamamlanır!
    if sv_code and check_incompletion:
        inspect_and_resolve_incompletion_log(session, talep, kalemler, sv_code, doldurulan, uyarilar, scope="header")

    # =========================================================================
    # BÖLÜM 2 (EN SON): BAŞLIK %100 BİTTİKTEN SONRA KALEM VERİLERİ GİRİLİR!
    # =========================================================================
    tbl, _, col_map = ensure_va01_item_table(session)
    if tbl is None:
        msg = "VA01 kalem tablosuna ulaşılamadı; başlık ekranında zorunlu bir alan bekliyor olabilir."
        uyarilar.append(msg)
        return make_result(session, False, msg, doldurulan, uyarilar, "item_table_unreachable")

    uretim_yeri_hdr = str(talep.get("uretimYeri") or "").strip()
    if uretim_yeri_hdr == "9999":
        uretim_yeri_hdr = ""
    zorla_kalem_tipi = bool(talep.get("zorlaKalemTipi", False))

    kalem_yazilan = 0
    fiyat_yazilan = 0
    pyp_yazilan = 0
    next_scroll_hint = 0

    for idx, k in enumerate(kalemler):
        malz = str(k.get("malzemeNo") or "").strip()
        if not malz:
            continue

        tbl, col_map, row_in_page, abs_row = find_next_empty_item_row(session, next_scroll_hint)
        if tbl is None or row_in_page < 0:
            uyarilar.append(f"Kalem #{idx + 1} ({malz}) için boş tablo satırı bulunamadı.")
            break

        miktar = format_sap_dec(str(k.get("miktar") or ""))
        birim = str(k.get("olcuBirimi") or "").strip()
        teslim_trh = str(k.get("teslimTarihi") or "").strip()
        ust_kalem = str(k.get("ustKalem") or "").strip()
        kalem_tipi = str(k.get("kalemTipi") or "").strip()
        sevkiyat_nok = str(k.get("sevkiyatNoktasi") or "").strip()
        if sevkiyat_nok == "9999":
            sevkiyat_nok = ""

        if not set_table_cell(session, col_map, ["RV45A-MABNR"], row_in_page, malz):
            continue
        set_table_cell(session, col_map, ["RV45A-KWMENG"], row_in_page, miktar)
        set_table_cell(session, col_map, ["VBAP-VRKME"], row_in_page, birim)
        if teslim_trh:
            set_table_cell(session, col_map, ["RV45A-ETDAT"], row_in_page, teslim_trh)
        if ust_kalem:
            set_table_cell(session, col_map, ["VBAP-UEPOS"], row_in_page, ust_kalem)
        if zorla_kalem_tipi and kalem_tipi:
            set_table_cell(session, col_map, ["VBAP-PSTYV"], row_in_page, kalem_tipi)
        elif ust_kalem and kalem_tipi in ("Y21F", "TANN"):
            set_table_cell(session, col_map, ["VBAP-PSTYV"], row_in_page, kalem_tipi)
        if uretim_yeri_hdr:
            set_table_cell(session, col_map, ["VBAP-WERKS"], row_in_page, uretim_yeri_hdr)
        if sevkiyat_nok:
            set_table_cell(session, col_map, ["VBAP-VSTEL"], row_in_page, sevkiyat_nok)

        kalem_yazilan += 1

        if sv_code:
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.55)
            dismiss_popups_and_atp(session, max_steps=25, adim=f"Kalem #{idx + 1} ({malz}) & ATP")

            if status_type(session) == "E":
                err_item = status_text(session)
                uyarilar.append(f"SAP Kalem #{idx + 1} ({malz}) Hatası: {err_item}")
                return make_result(session, False, f"VA01 Kalem #{idx + 1} ({malz}) hatası: {err_item}", doldurulan, uyarilar, "sap_item_error")

            fiyat = format_sap_dec(str(k.get("birimFiyat") or ""))
            pb = str(k.get("paraBirimi") or "").strip()
            pyp = str(k.get("pypOgesi") or "").strip()
            ic_sip = str(k.get("icSiparis") or "").strip()

            if any([fiyat, pb, pyp, ic_sip]):
                tbl2, col_map2, r2 = locate_entered_item_row(session, malz, abs_row)
                if tbl2 is not None and r2 >= 0:
                    degisti = False
                    if fiyat and set_table_cell(session, col_map2, ["KOMV-KBETR", "RV45A-KBETR"], r2, fiyat):
                        fiyat_yazilan += 1
                        degisti = True
                    if pb and set_table_cell(session, col_map2, ["KOMV-WAERS", "KOMV-KOEI1", "VBAP-WAERK"], r2, pb):
                        degisti = True
                    if pyp and set_table_cell(session, col_map2, ["VBAP-PS_PSP_PNR", "COBL-PS_POSID"], r2, pyp):
                        pyp_yazilan += 1
                        degisti = True
                    if ic_sip and set_table_cell(session, col_map2, ["VBAP-AUFNR", "COBL-AUFNR"], r2, ic_sip):
                        degisti = True

                    if degisti:
                        session.findById("wnd[0]").sendVKey(0)
                        time.sleep(0.45)
                        dismiss_popups_and_atp(session, max_steps=15, adim=f"Kalem #{idx + 1} Fiyat/PYP")

            next_scroll_hint = max(0, abs_row)

    if fiyat_yazilan > 0 or pyp_yazilan > 0:
        doldurulan.append(f"Birim Fiyat={fiyat_yazilan}, PYP={pyp_yazilan}")
    doldurulan.append(f"Kalem={kalem_yazilan}/{len(kalemler)}")

    try:
        tbl_end, _, _ = ensure_va01_item_table(session)
        if tbl_end is not None and int(getattr(tbl_end.verticalScrollbar, "position", 0)) > 0:
            tbl_end.verticalScrollbar.position = 0
    except Exception:
        pass

    # ── BÖLÜM 3: Son Eksiklik Günlüğü Kontrolü (Kalem Eksikleri Dahil — KAYDETMEDEN!) ──
    if sv_code and check_incompletion:
        inspect_and_resolve_incompletion_log(session, talep, kalemler, sv_code, doldurulan, uyarilar, scope="all")

    kalan_eksik_sayisi = len(TELEMETRY.eksiklik_kalan)
    if status_type(session) == "E":
        err_end = status_text(session)
        return make_result(session, False, f"SAP durum çubuğunda hata mesajı kaldı: {err_end}", doldurulan, uyarilar, "sap_error")

    ozet_mesaj = (
        f"VA01 dolduruldu (KAYDEDİLMEDİ) — SAP Eksiklik Günlüğünde {kalan_eksik_sayisi} eksik alan kaldı."
        if kalan_eksik_sayisi > 0
        else "VA01 önce tüm başlık verileri (Eksiklik Günlüğü dahil), en son kalemler ve Kullanılabilirlik Kontrolü (ATP) ile eksiksiz dolduruldu (KAYDEDİLMEDİ)."
    )

    # DİKKAT: HİÇBİR KOŞULDA KAYDETME (SAP Save / Ctrl+S YOK)!
    return make_result(
        session,
        ok=True,
        mesaj=ozet_mesaj,
        doldurulan=doldurulan,
        uyarilar=uyarilar,
        hata_kodu="incompletion_remaining" if kalan_eksik_sayisi > 0 else None,
    )


def main() -> None:
    session = None
    try:
        payload = read_stdin_json()
        session = get_or_open_session(payload)
        res = fill_va01(session, payload)
        log("RESULT_JSON:" + json.dumps(res, ensure_ascii=False))
    except SystemExit:
        raise
    except Exception as e:
        tb = traceback.format_exc()
        err_res = make_result(session, False, f"VA01 Python otomasyon hatası: {e}", [], [str(e)], "python_exception", tb)
        log("RESULT_JSON:" + json.dumps(err_res, ensure_ascii=False))
        sys.exit(0)


if __name__ == "__main__":
    main()
