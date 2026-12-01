#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UGES SD Kontrol — KKP CANLI SAP GUI VA01 Ana Otomasyon & Eksiklik Günlüğü Çözücü (ASLA KAYDETMEZ!)
==================================================================================================
Zorunlu Çalışma Kuralları:
1. F4 Müşteri Arama: 'Müşteriler (genel)' penceresinde 1. satırda değil, doğrudan 4. satırdaki 'Ad' alanında (G_SELFLD_TAB-LOW[3,24]) arar.
2. ÖNCE BAŞLIK & EKSİKLİK GÜNLÜĞÜ ZORUNLU KİLİDİ:
   - Müşteri (Son Kullanıcı Müşt.), Aselsan sözleşme no, S.Ö. CRM Belge No, Fatura Tipi,
     Orjinal Sözleşme tutarı, Sözleşme Başlangıcı, Sözleşme bitiş trh. ve Szl. İmza Tarihi
     tamamen dolmadan KESİNLİKLE kalem verileri girilmez!
3. EN SON KALEMLER & KULLANILABİLİRLİK KONTROLÜ (ATP):
   - Başlık eksiksiz tamamlandıktan sonra kalemler girilir; Kullanılabilirlik Kontrolü (SAPLATPC) ekranında
     doğrudan Değiştir + F6 (Shift+F6 = sendVKey(18) / btn[18]) ile 'Kontrol etmeden devam et' denilerek geçilir.
4. HİÇBİR KOŞULDA KAYDETMEZ (SAP Save / Ctrl+S yasaktır).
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
    extract_grid_columns,
    extract_kunnr_or_name,
    find_first,
    find_input_by_screen_label,
    find_next_empty_item_row,
    format_sap_dec,
    get_or_open_session,
    is_alv_grid_control,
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
    VA01'de 'Düzenle -> Eksiklik günlüğü (Ctrl+F8)' ekranını üst menüden veya Ctrl+F8 (VKey 32) ile açar.
    Dönüş: Eksiklik günlüğü ekranı açıldıysa True, 'Belge tamamlandı' (eksik yok) ise False.
    """
    if _is_on_incompletion_screen(session):
        TELEMETRY.eksiklik_kontrol_edildi = True
        return True

    if status_type(session) in ("E", "W"):
        try:
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.25)
        except Exception:
            pass

    opened_action = ""
    try:
        mbar = session.findById("wnd[0]/mbar")
        m_cnt = int(getattr(mbar.Children, "Count", 0))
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

    if not opened_action and not _is_on_incompletion_screen(session):
        try:
            session.findById("wnd[0]").sendVKey(32)
            opened_action = "Ctrl+F8 (sendVKey 32)"
            time.sleep(0.45)
        except Exception:
            pass

    dismiss_popups_and_atp(session, max_steps=5, adim=f"{etiket} ({opened_action or 'Ctrl+F8'})")

    if status_type(session) == "E":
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
    KKP CANLI 'Yarat Standart Satış: Eksiklik günlüğü' ekranındaki ALV Grid (GuiShell SubType=GridView / GuiGridView)
    veya GuiTableControl içerisinden ('Kalem' | 'Kısa tanım' | 'Eksik veriler') satırlarını okur.
    """
    rows: list[dict] = []
    if not _is_on_incompletion_screen(session):
        return rows, None, ""

    try:
        w0_usr = session.findById("wnd[0]/usr")
    except Exception:
        return rows, None, ""

    # Splitter -> Container -> GuiShell (GridView) 6-10 seviye derinde olabildiği için max_depth=12!
    ctrls = collect_controls(w0_usr, max_depth=12)

    # 1) ALV Grid (GuiShell SubType='GridView' veya GuiGridView — KKP CANLI birincil Eksiklik Günlüğü yapısı!)
    for c in ctrls:
        try:
            if not is_alv_grid_control(c):
                continue
            rc = int(getattr(c, "RowCount", 0) or 0)
            cols = extract_grid_columns(c)
            if rc <= 0 or not cols:
                return [], c, "grid"

            for r in range(min(rc, 50)):
                col_vals: list[tuple[int, str, str]] = []
                for c_idx, col in enumerate(cols):
                    try:
                        v = str(c.GetCellValue(r, col) or "").strip()
                    except Exception:
                        v = ""
                    col_vals.append((c_idx, col, v))

                non_empty = [(i, col, v) for i, col, v in col_vals if v and v.strip("0 ") != ""]
                if not non_empty:
                    continue

                kalem_val = ""
                kisa_tanim = ""
                eksik_veri = ""
                teknik_val = ""

                for c_idx, col, v in col_vals:
                    if not v:
                        continue
                    cu = col.upper()
                    if any(k in cu for k in ("POSNR", "VBELP")) or c_idx == 0:
                        if v.strip("0 ") != "":
                            kalem_val = v
                    elif any(k in cu for k in ("FDNAM", "FNAME")):
                        teknik_val = v
                    elif any(k in cu for k in ("FTEXT", "SCRTEXT", "DDTEXT", "STATXT")):
                        eksik_veri = v
                    elif any(k in cu for k in ("KTEXT", "VTEXT", "PARVW", "BEZEI")) or c_idx == 1:
                        if not kisa_tanim:
                            kisa_tanim = v
                    elif not eksik_veri:
                        eksik_veri = v

                if not eksik_veri and not kisa_tanim:
                    eksik_veri = " | ".join(v for _, _, v in non_empty)

                birlesik = f"{kisa_tanim} - {eksik_veri}" if (kisa_tanim and eksik_veri) else (eksik_veri or kisa_tanim)
                rows.append({
                    "satir": r,
                    "kalemNo": kalem_val or "Başlık",
                    "kalem": kalem_val or "Başlık",
                    "kisaTanim": kisa_tanim,
                    "eksikVeri": eksik_veri,
                    "alanTanimi": birlesik,
                    "teknikAlan": teknik_val,
                    "detay": " | ".join(v for _, _, v in col_vals if v),
                })
            return rows, c, "grid"
        except Exception:
            continue

    # 2) Klasik GuiTableControl yedek desteği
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

                birlesik = f"{kisa_tanim} - {eksik_veri}" if (kisa_tanim and eksik_veri) else (eksik_veri or kisa_tanim)
                rows.append({
                    "satir": r,
                    "kalemNo": kalem_val or "Başlık",
                    "kalem": kalem_val or "Başlık",
                    "kisaTanim": kisa_tanim,
                    "eksikVeri": eksik_veri,
                    "alanTanimi": birlesik,
                    "teknikAlan": teknik_val,
                    "detay": " | ".join(ct for _, _, ct in col_cells if ct),
                })
            return rows, c, "table"
        except Exception:
            continue

    return rows, None, ""


def _press_verileri_tamamla(session, cur_ctrl, cur_kind: str, row_idx: int) -> bool:
    """ALV Grid veya Table üzerinde yalnızca hedef satırı seçip 'Verileri tamamla' butonuna basar."""
    try:
        if cur_kind == "grid":
            try:
                cur_ctrl.clearSelection()
            except Exception:
                pass
            cur_ctrl.currentCellRow = row_idx
            cur_ctrl.selectedRows = str(row_idx)
        elif cur_kind == "table":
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

        # 1. Öncelik: wnd[0]/tbar[1] üzerindeki 'Verileri tamamla' butonu (Görsel 2'deki 4. buton!)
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

        # 2. Öncelik: F2 (sendVKey 2) veya çift tıklama
        session.findById("wnd[0]").sendVKey(2)
        time.sleep(0.45)
        if _is_on_incompletion_screen(session) and cur_kind == "grid":
            try:
                cur_ctrl.doubleClickCurrentCell()
                time.sleep(0.45)
            except Exception:
                pass
        return not _is_on_incompletion_screen(session)
    except Exception:
        return False


def _calc_items_total(kalemler: list[dict]) -> str:
    total = 0.0
    for k in kalemler:
        try:
            m_raw = str(k.get("miktar") or "0")
            f_raw = str(k.get("birimFiyat") or "0")
            m = float(m_raw.replace(".", "").replace(",", ".") if "," in m_raw else m_raw)
            f = float(f_raw.replace(".", "").replace(",", ".") if "," in f_raw else f_raw)
            total += m * f
        except Exception:
            continue
    return format_sap_dec(f"{total:.2f}") if total > 0 else ""


def _find_partner_cell_on_partner_screen(session, partner_keywords: tuple[str, ...] = ("SON KULLANICI",)):
    """Başlık -> Muhataplar (tblSAPMV45ATCTRL_PE_PARTNER) ekranındaysak ilgili muhatap satırının 'Müşteri' hücresini bulur."""
    try:
        usr = session.findById("wnd[0]/usr")
        for c in collect_controls(usr, max_depth=9):
            if str(getattr(c, "Type", "") or "") != "GuiTableControl":
                continue
            cid = str(getattr(c, "Id", "") or "")
            if "PARTNER" not in cid.upper():
                continue
            vis = int(getattr(c, "VisibleRowCount", 12) or 12)
            cols = int(getattr(c.Columns, "Count", 0) or 0)
            for r in range(min(vis, 20)):
                row_txt = ""
                partner_cell = None
                for col_i in range(cols):
                    try:
                        cl = c.GetCell(r, col_i)
                        cn = str(getattr(cl, "Name", "") or "").upper()
                        ct = str(getattr(cl, "Text", "") or "").strip()
                        ctype = str(getattr(cl, "Type", "") or "")
                        if ctype == "GuiComboBox":
                            ct = f"{ct} {getattr(cl, 'Key', '')}"
                        row_txt += " " + norm_compare(ct)
                        if ("PARTNER" in cn or "KUNNR" in cn) and "PARVW" not in cn and getattr(cl, "Changeable", True):
                            partner_cell = cl
                    except Exception:
                        continue
                if partner_cell is not None and any(kw in row_txt for kw in partner_keywords):
                    return partner_cell
    except Exception:
        pass
    return None


def _opportunistic_fill_contract_screen(session, talep: dict, kalemler: list[dict], doldurulan: list[str]) -> int:
    """
    'Verileri tamamla' ile ASELSAN sözleşme / Ek Veriler B ekranına düşüldüğünde, aynı ekranda yer alan
    diğer boş başlık eksik alanlarını da etiketlerinden bulup tek seferde doldurur.
    """
    filled_cnt = 0
    orj_tutar = format_sap_dec(str(talep.get("orijinalSozlesmeTutari") or "")) or _calc_items_total(kalemler)
    field_specs = [
        (("ASELSAN SOZLESME", "SOZLESME NO"), str(talep.get("aselsanSozlesmeNo") or talep.get("sasNo") or "SS").strip(), "Aselsan sözleşme no"),
        (("CRM BELGE", "S O CRM"), str(talep.get("crmTeklifNo") or "").strip(), "S.Ö. CRM Belge No"),
        (("FATURA TIPI",), str(talep.get("faturaTipi") or "M").strip(), "Fatura tipi"),
        (("ORJINAL SOZLESME", "ORIJINAL SOZLESME", "SOZLESME TUTAR"), orj_tutar, "Orjinal sözleşme tutarı"),
        (("SOZLESME BASLANGIC", "SOZLESME BSL"), str(talep.get("sozlesmeBaslangic") or talep.get("sozlesmeImzaTarihi") or talep.get("sasTarihi") or "").strip(), "Sözleşme başlangıcı"),
        (("SOZLESME BITIS", "SOZ BITIS"), str(talep.get("sozlesmeBitis") or talep.get("sozlesmeTeslimTarihi") or talep.get("istenenTeslimTarihi") or "").strip(), "Sözleşme bitiş trh."),
        (("IMZA TARIH", "SZL IMZA"), str(talep.get("sozlesmeImzaTarihi") or talep.get("sozlesmeBaslangic") or talep.get("sasTarihi") or "").strip(), "Szl.imza tarihi"),
    ]
    for kw_tuple, val, label_tr in field_specs:
        if not val:
            continue
        inp = find_input_by_screen_label(session, kw_tuple)
        if inp is None:
            continue
        cur_txt = str(getattr(inp, "Text", "") or "").strip()
        if not cur_txt and write_control_value(inp, val):
            filled_cnt += 1
            TELEMETRY.eksiklik_giderilen.append({
                "kalem": "Başlık",
                "alan": label_tr,
                "alanTanimi": label_tr,
                "teknikAlan": str(getattr(inp, "Name", "") or ""),
                "girilenDeger": val,
                "yazilanDeger": val,
            })
            tag = f"{label_tr}={val}"
            if tag not in doldurulan:
                doldurulan.append(tag)
    return filled_cnt


def _resolve_incompletion_value_and_fill(
    session,
    gf,
    hedef: dict,
    talep: dict,
    kalemler: list[dict],
    sv_code: str,
    doldurulan: list[str],
) -> tuple[bool, str]:
    """
    'Verileri tamamla' sonrası odaklanan SAP alanını (veya etiket eşleşmesiyle bulunan alanı) doldurur.
    """
    # gf düzenlenebilir bir giriş kutusu değilse (sekme/tablo başlığına odaklandıysa) etiketten bul!
    if gf is not None and str(getattr(gf, "Type", "") or "") not in ("GuiTextField", "GuiCTextField", "GuiComboBox"):
        gf = None

    f_name = str(getattr(gf, "Name", "") or "").upper().strip() if gf is not None else str(hedef.get("teknikAlan") or "").upper()
    desc_norm = norm_compare(f"{hedef.get('kisaTanim', '')} {hedef.get('eksikVeri', '')} {hedef.get('alanTanimi', '')}")

    target_item: dict = kalemler[0] if kalemler else {}
    kh = re.sub(r"\D+", "", str(hedef.get("kalem") or "")).lstrip("0")
    if kh and kalemler:
        for idx, k in enumerate(kalemler):
            kno = str(k.get("kalemNo") or "").strip().lstrip("0")
            if kno == kh or (kh.isdigit() and int(kh) in (idx + 1, (idx + 1) * 10)):
                target_item = k
                break

    # 1) SON KULLANICI MÜŞTERİ / MUHATAP ALANI ('Son Kullanıcı Müşt. - Müşteri')
    is_partner_field = (
        "SON KULLANICI" in desc_norm
        or "MUSTERI" in desc_norm
        or "GVS_TC_DATA-REC-PARTNER" in f_name
    )
    if is_partner_field:
        target_partner_ctrl = gf if gf is not None else _find_partner_cell_on_partner_screen(session, ("SON KULLANICI",))
        if target_partner_ctrl is not None:
            raw_sk = str(talep.get("sonKullanici") or "").strip()
            raw_sv = str(talep.get("siparisVeren") or "").strip()
            sk_code, sk_name = extract_kunnr_or_name(raw_sk)
            if not sk_code:
                if not sk_name or norm_compare(sk_name) == norm_compare(raw_sv):
                    sk_code = sv_code
                else:
                    sk_code = resolve_customer_via_f4(session, str(getattr(target_partner_ctrl, "Id", "")), sk_name) or sv_code
            if sk_code and write_control_value(target_partner_ctrl, sk_code):
                return True, sk_code
        return False, ""

    # 2) 7 ASELSAN SÖZLEŞME / CRM / FATURA TİPİ / TARİH BAŞLIK ALANI + STANDART SAP ALANLARI
    val = ""
    label_Sync: tuple[str, ...] = ()

    if "ASELSAN SOZLESME" in desc_norm or ("SOZLESME NO" in desc_norm and "CRM" not in desc_norm) or "SOZNO" in f_name:
        val = str(talep.get("aselsanSozlesmeNo") or talep.get("sasNo") or "SS").strip()
        label_Sync = ("ASELSAN SOZLESME", "SOZLESME NO")
    elif "CRM" in desc_norm or "CRM" in f_name:
        val = str(talep.get("crmTeklifNo") or "").strip()
        label_Sync = ("CRM BELGE", "S O CRM", "CRM")
    elif "FATURA TIPI" in desc_norm or "FATTIP" in f_name or "FKART" in f_name:
        val = str(talep.get("faturaTipi") or "M").strip()
        label_Sync = ("FATURA TIPI",)
    elif "SOZLESME TUTAR" in desc_norm or "ORJINAL" in desc_norm or "ORIJINAL" in desc_norm or "TUTAR" in f_name:
        val = format_sap_dec(str(talep.get("orijinalSozlesmeTutari") or "")) or _calc_items_total(kalemler)
        label_Sync = ("ORJINAL SOZLESME", "ORIJINAL SOZLESME", "SOZLESME TUTAR")
    elif "IMZA TARIH" in desc_norm or "IMZA" in f_name:
        val = str(talep.get("sozlesmeImzaTarihi") or talep.get("sozlesmeBaslangic") or talep.get("sasTarihi") or "").strip()
        label_Sync = ("IMZA TARIH", "SZL IMZA")
    elif "SOZLESME BASLANGIC" in desc_norm or "SOZLESME BSL" in desc_norm or "GUEBG" in f_name or "VBEGDAT" in f_name:
        val = str(talep.get("sozlesmeBaslangic") or talep.get("sozlesmeImzaTarihi") or talep.get("sasTarihi") or "").strip()
        label_Sync = ("SOZLESME BASLANGIC", "SOZLESME BSL")
    elif "SOZLESME BITIS" in desc_norm or "SOZ BITIS" in desc_norm or "GUEEN" in f_name or "VENDDAT" in f_name:
        val = str(talep.get("sozlesmeBitis") or talep.get("sozlesmeTeslimTarihi") or talep.get("istenenTeslimTarihi") or "").strip()
        label_Sync = ("SOZLESME BITIS", "SOZ BITIS")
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

    target_ctrl = gf if gf is not None else (find_input_by_screen_label(session, label_Sync) if label_Sync else None)
    wrote_main = bool(target_ctrl is not None and val and write_control_value(target_ctrl, val))

    # Aynı ekrandaki diğer boş sözleşme/CRM alanlarını da tek seferde doldur!
    extra_cnt = _opportunistic_fill_contract_screen(session, talep, kalemler, doldurulan)
    if wrote_main or extra_cnt > 0:
        return True, val or f"+{extra_cnt} alan"

    return False, ""


def _advance_back_to_incompletion_log(session, adim_etiket: str) -> None:
    pressed_next = False
    try:
        tbar1 = session.findById("wnd[0]/tbar[1]")
        for b_idx in range(int(getattr(tbar1.Children, "Count", 0))):
            btn = tbar1.Children(b_idx)
            lbl = norm_compare(f"{getattr(btn, 'Text', '')} {getattr(btn, 'Tooltip', '')}")
            if any(k in lbl for k in ("SONRAKI", "NEXT DATA")):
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

    sbar_norm = norm_compare(status_text(session))
    if not _is_on_incompletion_screen(session) and "BELGE TAMAM" not in sbar_norm and status_type(session) != "E":
        open_incompletion_log(session, adim_etiket)


def inspect_and_resolve_incompletion_log(
    session,
    talep: dict,
    kalemler: list[dict],
    sv_code: str,
    doldurulan: list[str],
    uyarilar: list[str],
    scope: str = "all",
) -> list[dict]:
    """
    Düzenle -> Eksiklik günlüğü (Ctrl+F8) ekranını açıp eksik alanları 'Verileri tamamla' ile doldurur
    ve geriye kalan (varsa) eksiklik satırlarını döner.
    """
    etiket = "Başlık Eksiklik Günlüğü" if scope == "header" else "Eksiklik Günlüğü"
    kalan_liste: list[dict] = []
    try:
        has_log = open_incompletion_log(session, etiket)
        if not has_log:
            doldurulan.append(f"{etiket}=Tamam (Eksik Yok)")
            return_to_va01_overview(session)
            return []

        ilk_rows, _, _ = _read_incompletion_rows(session)
        if not TELEMETRY.eksiklik_ilk or scope == "header":
            TELEMETRY.eksiklik_ilk = ilk_rows
        if not ilk_rows:
            return_to_va01_overview(session)
            return []

        denenen_imzalar: set[str] = set()

        for _ in range(min(len(ilk_rows) + 6, 20)):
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

            wrote, used_val = _resolve_incompletion_value_and_fill(session, gf, hedef, talep, kalemler, sv_code, doldurulan)
            if wrote:
                _advance_back_to_incompletion_log(session, f"{etiket} ({hedef.get('alanTanimi')})")
                if status_type(session) != "E":
                    tag_item = {
                        "kalem": hedef.get("kalem"),
                        "alan": hedef.get("alanTanimi"),
                        "alanTanimi": hedef.get("alanTanimi"),
                        "teknikAlan": f_name,
                        "girilenDeger": used_val,
                        "yazilanDeger": used_val,
                    }
                    if not any(x.get("alanTanimi") == tag_item["alanTanimi"] for x in TELEMETRY.eksiklik_giderilen):
                        TELEMETRY.eksiklik_giderilen.append(tag_item)
                    tag = f"{hedef.get('alanTanimi')}={used_val}"
                    if tag not in doldurulan:
                        doldurulan.append(tag)
                else:
                    TELEMETRY.record_sbar(session, f"{etiket} Değer Hatası ({hedef.get('alanTanimi')})")
                    try:
                        session.findById("wnd[0]").sendVKey(12)
                        time.sleep(0.3)
                    except Exception:
                        pass
            else:
                try:
                    session.findById("wnd[0]").sendVKey(3)
                    time.sleep(0.35)
                except Exception:
                    pass

        # Kalan eksikleri doğrula
        if _is_on_incompletion_screen(session) or open_incompletion_log(session, f"{etiket} Doğrulama"):
            son_rows, _, _ = _read_incompletion_rows(session)
            for r in son_rows:
                kalem_digits = re.sub(r"\D+", "", str(r.get("kalem") or "")).lstrip("0")
                if scope == "header" and kalem_digits != "":
                    continue
                kalan_liste.append({k: v for k, v in r.items() if k != "_sig"})

        TELEMETRY.eksiklik_kalan = kalan_liste
        if kalan_liste:
            ozet_str = ", ".join(f"{r.get('kalem')}: {r.get('alanTanimi')}" for r in kalan_liste[:8])
            uyarilar.append(f"{etiket} içinde {len(kalan_liste)} eksik alan kaldı: {ozet_str}")

        return_to_va01_overview(session)
        return kalan_liste
    except Exception as ex:
        log(f"WARN: {etiket} kontrolünde uyarı: {ex}")
        return_to_va01_overview(session)
        return kalan_liste


def fill_va01(session, payload: dict) -> dict:
    talep = payload.get("talep") or {}
    kalemler = payload.get("kalemler") or []
    doldurulan: list[str] = []
    uyarilar: list[str] = []

    try:
        session.findById("wnd[0]").maximize()
    except Exception:
        pass

    # =========================================================================
    # BÖLÜM 1: ÖNCE TÜM BAŞLIK VERİLERİ + 8 EKSİKLİK GÜNLÜĞÜ ALANI TAMAMLANIR!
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

    # ── 1.2: Başlık Muhatapları (F4 aramasında doğrudan 4. satır 'Ad' alanında arar!) ──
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
            doldurulan.append(f"Sipariş Veren (F4-Ad)={sv_code}")
        else:
            uyarilar.append(f"'{sv_name}' için F4 4. satır 'Ad' aramasında müşteri kodu bulunamadı.")
    elif sv_code and set_if_exists(session, kuagv_ids, sv_code):
        doldurulan.append(f"Sipariş Veren={sv_code}")

    if not sv_code:
        return make_result(
            session,
            False,
            "Sipariş Veren müşteri kodu çözümlenemediği için kalem girişine geçilmedi.",
            doldurulan,
            uyarilar,
            "missing_sold_to",
        )

    kuwev_obj = find_first(session, kuwev_ids)
    if not ta_code:
        if not ta_name or norm_compare(ta_name) == norm_compare(sv_name):
            ta_code = sv_code
        elif kuwev_obj is not None:
            ta_code = resolve_customer_via_f4(session, kuwev_obj.Id, ta_name)
            if ta_code:
                doldurulan.append(f"Malı Teslim Alan (F4-Ad)={ta_code}")

    if ta_code and set_if_exists(session, kuwev_ids, ta_code) and f"Malı Teslim Alan (F4-Ad)={ta_code}" not in doldurulan:
        doldurulan.append(f"Malı Teslim Alan={ta_code}")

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

    session.findById("wnd[0]").sendVKey(0)
    time.sleep(0.5)
    dismiss_popups_and_atp(session, max_steps=10, adim="Başlık Verileri Doğrulama")
    if status_type(session) == "E":
        err_hdr = status_text(session)
        return make_result(session, False, f"VA01 başlık verileri hatası: {err_hdr}", doldurulan, [err_hdr], "sap_header_error")

    # ── 1.4: ZORUNLU BAŞLIK EKSİKLİK GÜNLÜĞÜ KİLİDİ (Dolmadan Kalemlere KESİNLİKLE Geçilmez!) ──
    # Müşteri, Aselsan sözleşme no, S.Ö. CRM Belge No, Fatura Tipi, Orjinal Sözleşme tutarı,
    # Sözleşme Başlangıcı, Sözleşme bitiş trh., Szl. İmza Tarihi burada eksiksiz doldurulur!
    kalan_baslik = inspect_and_resolve_incompletion_log(session, talep, kalemler, sv_code, doldurulan, uyarilar, scope="header")
    if kalan_baslik:
        eksik_adlar = ", ".join(str(r.get("alanTanimi") or "-") for r in kalan_baslik[:8])
        return make_result(
            session,
            ok=False,
            mesaj=f"Başlık Eksiklik Günlüğündeki zorunlu alanlar ({eksik_adlar}) tamamlanmadan kalem verileri girilmedi!",
            doldurulan=doldurulan,
            uyarilar=uyarilar,
            hata_kodu="header_incompletion_remaining",
        )

    # =========================================================================
    # BÖLÜM 2 (EN SON): TÜM BAŞLIK EKSİKLERİ BİTTİKTEN SONRA KALEMLER GİRİLİR!
    # Kullanılabilirlik Kontrolünde Değiştir+F6 (VKey 18) ile kontrol etmeden devam edilir.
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

        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.55)
        # Kullanılabilirlik kontrolü açılırsa Değiştir + F6 (sendVKey 18) ile kontrol etmeden devam eder!
        dismiss_popups_and_atp(session, max_steps=25, adim=f"Kalem #{idx + 1} ({malz}) & ATP (Değiştir+F6)")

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
    if bool(payload.get("checkIncompletionLog", True)):
        inspect_and_resolve_incompletion_log(session, talep, kalemler, sv_code, doldurulan, uyarilar, scope="all")

    kalan_eksik_sayisi = len(TELEMETRY.eksiklik_kalan)
    if status_type(session) == "E":
        err_end = status_text(session)
        return make_result(session, False, f"SAP durum çubuğunda hata mesajı kaldı: {err_end}", doldurulan, uyarilar, "sap_error")

    ozet_mesaj = (
        f"VA01 dolduruldu (KAYDEDİLMEDİ) — SAP Eksiklik Günlüğünde {kalan_eksik_sayisi} eksik alan kaldı."
        if kalan_eksik_sayisi > 0
        else "VA01 önce 8 başlık eksik alanı, ardından kalemler (Değiştir+F6 ATP geçişli) ile eksiksiz dolduruldu (KAYDEDİLMEDİ)."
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
