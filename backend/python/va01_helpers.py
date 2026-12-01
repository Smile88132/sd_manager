# -*- coding: utf-8 -*-
"""
UGES SD Kontrol — KKP CANLI SAP GUI VA01 Alt Seviye COM, F4 Arama, ATP Çözücü ve Telemetri Yardımcıları
KESİN KURAL: Hiçbir koşulda SAP Kaydet (Save / Ctrl+S) işlemi yapılmaz!
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class Va01Telemetry:
    def __init__(self) -> None:
        self.popuplar: list[dict] = []
        self.sistem_mesajlari: list[dict] = []
        self.eksiklik_kontrol_edildi: bool = False
        self.eksiklik_ilk: list[dict] = []
        self.eksiklik_giderilen: list[dict] = []
        self.eksiklik_kalan: list[dict] = []
        self._last_sbar_sig: str = ""

    def record_sbar(self, session, adim: str = "") -> dict | None:
        try:
            sbar = session.findById("wnd[0]/sbar")
            txt = str(getattr(sbar, "Text", "") or "").strip()
            mtype = str(getattr(sbar, "MessageType", "") or "").strip().upper()
            mid = str(getattr(sbar, "MessageId", "") or "").strip()
            mno = str(getattr(sbar, "MessageNumber", "") or "").strip()
            if not txt and not mtype:
                return None
            prog = str(getattr(session.Info, "Program", "") or "")
            scr = str(getattr(session.Info, "ScreenNumber", "") or "")
            sig = f"{mtype}|{mid}|{mno}|{txt}|{prog}:{scr}"
            entry = {
                "adim": adim,
                "tip": mtype or "I",
                "kod": f"{mid}{mno}".strip(),
                "metin": txt,
                "mesaj": txt,
                "ekran": f"{prog}:{scr}",
            }
            if sig != self._last_sbar_sig:
                self._last_sbar_sig = sig
                self.sistem_mesajlari.append(entry)
            return entry
        except Exception:
            return None

    def record_popup(self, wnd, wnd_name: str, aksiyon: str, adim: str = "") -> None:
        try:
            title = str(getattr(wnd, "Text", "") or "").strip()
            texts: list[str] = []
            buttons: list[str] = []
            for c in collect_controls(wnd, max_depth=6):
                try:
                    ctype = str(getattr(c, "Type", "") or "")
                    ctext = str(getattr(c, "Text", "") or "").strip()
                    cid = str(getattr(c, "Id", "") or "")
                    if ctype in ("GuiLabel", "GuiTextField", "GuiCTextField") and ctext:
                        if ctext not in texts and len(texts) < 12:
                            texts.append(ctext)
                    elif ctype == "GuiButton" and (ctext or cid):
                        b_desc = f"{ctext} ({cid.split('/')[-1]})".strip()
                        if b_desc not in buttons and len(buttons) < 8:
                            buttons.append(b_desc)
                except Exception:
                    continue
            joined = " | ".join(texts)[:500]
            self.popuplar.append({
                "adim": adim,
                "pencere": wnd_name,
                "baslik": title,
                "metin": joined,
                "icerik": joined,
                "butonlar": buttons,
                "aksiyon": aksiyon,
            })
        except Exception:
            pass


TELEMETRY = Va01Telemetry()


def log(msg: str) -> None:
    print(msg, flush=True)


def user_error(code: str, msg: str) -> None:
    clean = re.sub(r"[\r\n]+", " ", str(msg or "")).strip()
    log(f"USER_ERROR:{code}|{clean}")


def read_stdin_json() -> dict:
    raw_bytes = sys.stdin.buffer.read()
    raw = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    brace = raw.find("{")
    if brace > 0:
        raw = raw[brace:]
    if not raw:
        raise ValueError("stdin JSON verisi boş.")
    return json.loads(raw)


def status_text(session) -> str:
    try:
        return str(session.findById("wnd[0]/sbar").Text or "").strip()
    except Exception:
        return ""


def status_type(session) -> str:
    try:
        return str(session.findById("wnd[0]/sbar").MessageType or "").strip().upper()
    except Exception:
        return ""


def tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def norm_compare(s: str) -> str:
    t = tr_upper(str(s or ""))
    for src, dst in (("İ", "I"), ("Ş", "S"), ("Ğ", "G"), ("Ü", "U"), ("Ö", "O"), ("Ç", "C")):
        t = t.replace(src, dst)
    return re.sub(r"[^A-Z0-9]+", " ", t).strip()


def collect_controls(root, out: list | None = None, depth: int = 0, max_depth: int = 9) -> list:
    if out is None:
        out = []
    if depth > max_depth:
        return out
    try:
        cnt = int(root.Children.Count)
    except Exception:
        return out
    for i in range(min(cnt, 250)):
        try:
            ch = root.Children(i)
            out.append(ch)
            collect_controls(ch, out, depth + 1, max_depth)
        except Exception:
            continue
    return out


def capture_screen_snapshot(session) -> dict:
    snap: dict = {
        "transaction": "",
        "program": "",
        "screenNumber": "",
        "wnd0Title": "",
        "wnd1Title": "",
        "focusedId": "",
        "focusedName": "",
        "sbarTip": status_type(session),
        "sbarMesaj": status_text(session),
        "alanlar": [],
    }
    if session is None:
        return snap
    try:
        snap["transaction"] = str(getattr(session.Info, "Transaction", "") or "")
        snap["program"] = str(getattr(session.Info, "Program", "") or "")
        snap["screenNumber"] = str(getattr(session.Info, "ScreenNumber", "") or "")
    except Exception:
        pass
    try:
        w0 = session.findById("wnd[0]")
        snap["wnd0Title"] = str(getattr(w0, "Text", "") or "")
        gf = getattr(session.ActiveWindow, "GuiFocus", None)
        if gf is not None:
            snap["focusedId"] = str(getattr(gf, "Id", "") or "")
            snap["focusedName"] = str(getattr(gf, "Name", "") or "")
    except Exception:
        pass
    try:
        w1 = session.findById("wnd[1]")
        snap["wnd1Title"] = str(getattr(w1, "Text", "") or "")
    except Exception:
        pass

    alanlar: list[dict] = []
    for wname in ("wnd[1]", "wnd[0]"):
        try:
            w = session.findById(wname)
            for c in collect_controls(w, max_depth=7):
                if len(alanlar) >= 65:
                    break
                try:
                    ctype = str(getattr(c, "Type", "") or "")
                    if ctype not in ("GuiTextField", "GuiCTextField", "GuiComboBox", "GuiCheckBox", "GuiRadioButton", "GuiTableControl", "GuiGridView"):
                        continue
                    cid = str(getattr(c, "Id", "") or "")
                    if "[" in cid and not cid.endswith(",0]") and "G_SELFLD_TAB" not in cid:
                        continue
                    alanlar.append({
                        "id": cid,
                        "name": str(getattr(c, "Name", "") or ""),
                        "type": ctype,
                        "changeable": bool(getattr(c, "Changeable", False)),
                        "maxLength": int(getattr(c, "MaxLength", 0) or 0) if ctype in ("GuiTextField", "GuiCTextField") else 0,
                        "text": str(getattr(c, "Text", "") or "")[:80],
                    })
                except Exception:
                    continue
        except Exception:
            continue
    snap["alanlar"] = alanlar
    return snap


def find_first(session, ids: list[str]):
    for fid in ids:
        try:
            return session.findById(fid)
        except Exception:
            continue
    return None


def write_control_value(obj, val: str) -> bool:
    if obj is None or val is None or str(val).strip() == "":
        return False
    if not getattr(obj, "Changeable", True):
        return False
    v = str(val).strip()
    ctype = str(getattr(obj, "Type", "") or "")
    if ctype == "GuiComboBox":
        try:
            obj.key = v
            return True
        except Exception:
            v_norm = norm_compare(v)
            entries = getattr(obj, "Entries", None)
            if entries is not None:
                for e_idx in range(int(getattr(entries, "Count", 0))):
                    ent = entries.Item(e_idx)
                    ekey = str(getattr(ent, "Key", "") or "").strip()
                    eval_txt = str(getattr(ent, "Value", "") or "").strip()
                    if ekey.upper() == v.upper() or (v_norm and v_norm in norm_compare(eval_txt)):
                        obj.key = ekey
                        return True
        return False
    max_l = int(getattr(obj, "MaxLength", 0) or 0)
    obj.text = v[:max_l] if max_l > 0 else v
    return True


def set_if_exists(session, ids: list[str], val: str, fallback_names: list[str] | None = None) -> bool:
    if val is None or str(val).strip() == "":
        return False
    for fid in ids:
        try:
            obj = session.findById(fid)
            if write_control_value(obj, val):
                return True
        except Exception:
            continue
    if fallback_names:
        return set_by_field_name(session, fallback_names, val)
    return False


def set_by_field_name(session, field_names: list[str], val: str) -> bool:
    if val is None or str(val).strip() == "":
        return False
    targets = {fn.upper() for fn in field_names}
    try:
        usr = session.findById("wnd[0]/usr")
        for c in collect_controls(usr, max_depth=9):
            try:
                cname = str(getattr(c, "Name", "") or "").upper()
                cid = str(getattr(c, "Id", "") or "")
                if "[" in cid:
                    continue
                if cname in targets and write_control_value(c, val):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def is_alv_grid_control(c) -> bool:
    try:
        ctype = str(getattr(c, "Type", "") or "")
        subtype = str(getattr(c, "SubType", "") or "")
        return ctype == "GuiGridView" or (ctype == "GuiShell" and subtype == "GridView") or hasattr(c, "GetCellValue")
    except Exception:
        return False


def extract_grid_columns(grid_ctrl) -> list[str]:
    """pywin32 COM GuiCollection (ColumnOrder.Count / ColumnOrder(i)), liste veya metin formatından kolon adlarını çıkarır."""
    col_order = getattr(grid_ctrl, "ColumnOrder", None)
    if col_order is None:
        return []
    try:
        cnt = int(getattr(col_order, "Count", -1))
        if cnt >= 0:
            cols: list[str] = []
            for i in range(cnt):
                try:
                    cols.append(str(col_order(i)).strip())
                except Exception:
                    try:
                        cols.append(str(col_order.Item(i)).strip())
                    except Exception:
                        continue
            return [x for x in cols if x]
    except Exception:
        pass
    if isinstance(col_order, (list, tuple)):
        return [str(x).strip() for x in col_order if str(x).strip()]
    raw = str(col_order).strip()
    if raw.startswith("<COMObject"):
        return []
    return [col.strip() for col in re.split(r"[;\t,]+", raw) if col.strip()]


def find_input_by_screen_label(session, label_keywords: tuple[str, ...]):
    """
    Açık wnd[0]/usr ekranında (örn. Ek Veriler B / Sözleşme / Satış sekmesi) solundaki GuiLabel metni
    label_keywords ile eşleşen düzenlenebilir alanı (GuiTextField / GuiCTextField / GuiComboBox) bulur.
    """
    try:
        usr = session.findById("wnd[0]/usr")
    except Exception:
        return None

    ctrls = collect_controls(usr, max_depth=10)
    labels: list[tuple[int, int, str, object]] = []
    inputs: list[tuple[int, int, object]] = []

    for c in ctrls:
        try:
            ctype = str(getattr(c, "Type", "") or "")
            top = int(getattr(c, "ScreenTop", 0) or 0)
            left = int(getattr(c, "ScreenLeft", 0) or 0)
            if ctype == "GuiLabel":
                ltxt = norm_compare(str(getattr(c, "Text", "") or ""))
                if ltxt:
                    labels.append((top, left, ltxt, c))
            elif ctype in ("GuiTextField", "GuiCTextField", "GuiComboBox") and getattr(c, "Changeable", True):
                inputs.append((top, left, c))
        except Exception:
            continue

    for l_top, l_left, l_txt, _ in labels:
        if not any(kw in l_txt for kw in label_keywords):
            continue
        if l_top > 0:
            same_row = [
                (abs(i_top - l_top), i_left - l_left, inp)
                for i_top, i_left, inp in inputs
                if abs(i_top - l_top) <= 10 and i_left >= l_left - 5
            ]
            if same_row:
                same_row.sort(key=lambda x: (x[0], x[1]))
                return same_row[0][2]
    return None


def format_sap_dec(val_str: str) -> str:
    """SAP TR ekranı için ondalık ayırıcıyı virgül yapar ('1128.50' -> '1128,50', '1.128,00' -> '1128')."""
    s = str(val_str or "").strip()
    if not s:
        return ""
    if "," in s and "." in s:
        s = s.replace(".", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) == 2 and set(parts[1]) <= {"0"}:
            s = parts[0]
        else:
            s = s.replace(".", ",")
    if "," in s:
        p2 = s.split(",")
        if len(p2) == 2 and set(p2[1]) <= {"0"}:
            s = p2[0]
    return s


def extract_kunnr_or_name(raw: str) -> tuple[str, str]:
    s = str(raw or "").strip()
    if not s:
        return ("", "")
    if s.isdigit():
        return (s, "")
    m = re.match(r"^(\d{4,10})\s*[-:/|]\s*(.*)$", s)
    if m:
        return (m.group(1), m.group(2).strip())
    return ("", s)


# =====================================================================
#  ÇOK KADEMELİ KULLANILABİLİRLİK KONTROLÜ (ATP) & POPUP ÇÖZÜCÜ
# =====================================================================
def is_atp_screen(session) -> tuple[bool, str, str]:
    try:
        prog = str(getattr(session.Info, "Program", "") or "").upper()
        scr = str(getattr(session.Info, "ScreenNumber", "") or "")
        w0 = session.findById("wnd[0]")
        title0 = str(getattr(w0, "Text", "") or "")
        tnorm = norm_compare(title0)

        atp_prog = prog in ("SAPLATPC", "SAPLATP4", "RV03VFZZ")
        atp_title = any(
            kw in tnorm
            for kw in (
                "KULLANILABILIRLIK",
                "MALZEME KULLANILABILIRLIGI",
                "TESLIMAT ONERISI",
                "AVAILABILITY",
                "DELIVERY PROPOSAL",
            )
        )

        atp_ctrl = False
        mat_sig = ""
        if atp_prog or atp_title or (prog != "SAPMV45A" and scr in ("0500", "0400", "0100")):
            try:
                usr = session.findById("wnd[0]/usr")
                for idx in range(min(int(getattr(usr.Children, "Count", 0)), 30)):
                    ch = usr.Children(idx)
                    cn = str(getattr(ch, "Name", "") or "").upper()
                    ct = str(getattr(ch, "Text", "") or "").strip()
                    if any(p in cn for p in ("ATPCS", "MDEZ", "MDVP", "CORU", "PB_WEITER")):
                        atp_ctrl = True
                    if ct and not mat_sig and ("MATNR" in cn or "MAKTX" in cn or len(ct) >= 4):
                        mat_sig = ct[:30]
            except Exception:
                pass

        is_atp = atp_prog or atp_title or atp_ctrl
        sig = f"{prog}:{scr}:{tnorm}:{mat_sig}"
        return is_atp, title0, sig
    except Exception:
        return False, "", ""


def _resolve_atp_screen_step(session, same_atp_attempt: int) -> str:
    """
    KKP CANLI Kullanılabilirlik Kontrolü (SAPLATPC) Çözücüsü:
    1. Deneme (BİRİNCİL): Değiştir + F6 (Shift+F6 = VKey 18 / wnd[0]/tbar[1]/btn[18]) -> 'Kontrol etmeden devam et'!
    2. Deneme (Yedek): Tam stok varsa ve Shift+F6 pasifse F8 (btn[8] = Devam) veya teslimat önerisi (btn[6]/btn[7]/btn[5])
    3. Deneme: F3 (Geri / sendVKey 3)
    4. Deneme+: F12 (İptal / sendVKey 12)
    """
    if same_atp_attempt <= 1:
        # Önce tbar[1] içinde 'Kontrol etmeden devam et' / btn[18] (Değiştir+F6) butonunu dene
        try:
            b18 = session.findById("wnd[0]/tbar[1]/btn[18]")
            if getattr(b18, "Changeable", True):
                b18.press()
                return "wnd[0]/tbar[1]/btn[18] [Değiştir+F6 Kontrol Etmeden Devam]"
        except Exception:
            pass

        try:
            tbar1 = session.findById("wnd[0]/tbar[1]")
            for b_idx in range(int(getattr(tbar1.Children, "Count", 0))):
                btn = tbar1.Children(b_idx)
                lbl = norm_compare(f"{getattr(btn, 'Text', '')} {getattr(btn, 'Tooltip', '')}")
                if any(k in lbl for k in ("KONTROL ETMEDEN", "TEYIT ETMEDEN", "WITHOUT CONFIRM", "UNCONFIRM")):
                    cid = str(getattr(btn, "Id", "") or "tbar[1]/KontrolEtmedenDevam")
                    btn.press()
                    return f"{cid} [Değiştir+F6]"
        except Exception:
            pass

        # Doğrudan Değiştir + F6 (Shift+F6 = SAP VKey 18) kısayolunu gönder!
        session.findById("wnd[0]").sendVKey(18)
        return "wnd[0].sendVKey(18) [Değiştir+F6 Kontrol Etmeden Devam]"

    if same_atp_attempt == 2:
        for btn_id in (
            "wnd[0]/tbar[1]/btn[8]",
            "wnd[0]/tbar[1]/btn[6]",
            "wnd[0]/tbar[1]/btn[7]",
            "wnd[0]/tbar[1]/btn[5]",
            "wnd[0]/usr/btnPB_WEITER",
            "wnd[0]/usr/btnBUT1",
        ):
            try:
                b = session.findById(btn_id)
                if getattr(b, "Changeable", True):
                    b.press()
                    return btn_id
            except Exception:
                continue
        session.findById("wnd[0]").sendVKey(8)
        return "wnd[0].sendVKey(8) [F8-Devam]"

    if same_atp_attempt == 3:
        try:
            session.findById("wnd[0]/tbar[0]/btn[3]").press()
            return "wnd[0]/tbar[0]/btn[3] [F3-Geri]"
        except Exception:
            session.findById("wnd[0]").sendVKey(3)
            return "wnd[0].sendVKey(3) [F3-Geri]"

    try:
        session.findById("wnd[0]/tbar[0]/btn[12]").press()
        return "wnd[0]/tbar[0]/btn[12] [F12-ATP Çıkış]"
    except Exception:
        session.findById("wnd[0]").sendVKey(12)
        return "wnd[0].sendVKey(12) [F12-ATP Çıkış]"


def dismiss_popups_and_atp(session, max_steps: int = 30, adim: str = "") -> list[str]:
    notlar: list[str] = []
    TELEMETRY.record_sbar(session, adim or "Enter Sonrası")

    last_popup_sig = ""
    same_popup_attempt = 0
    last_atp_sig = ""
    same_atp_attempt = 0

    for _ in range(max_steps):
        progressed = False

        for wnd_name in ("wnd[2]", "wnd[1]"):
            try:
                w = session.findById(wnd_name)
                title_w = str(getattr(w, "Text", "") or "")
                tnorm_w = norm_compare(title_w)
                popup_sig = f"{wnd_name}:{tnorm_w}"
                if popup_sig == last_popup_sig:
                    same_popup_attempt += 1
                else:
                    last_popup_sig = popup_sig
                    same_popup_attempt = 1

                w_body_norm = norm_compare(
                    " ".join(str(getattr(c, "Text", "") or "") for c in collect_controls(w, max_depth=3))
                )
                if any(k in w_body_norm for k in ("KAYDEDILSIN MI", "BELGEYI KAYDET", "SAVE DOCUMENT", "SIPARISTEN CIK")):
                    for cancel_btn in (f"{wnd_name}/usr/btnSPOP-OPTION_CAN", f"{wnd_name}/tbar[0]/btn[12]", f"{wnd_name}/usr/btnSPOP-OPTION2"):
                        try:
                            session.findById(cancel_btn).press()
                            TELEMETRY.record_popup(w, wnd_name, f"{cancel_btn} [Kaydetme/Çıkma İptal]", adim)
                            progressed = True
                            time.sleep(0.25)
                            break
                        except Exception:
                            continue
                    if progressed:
                        break

                candidate_btns: list[str] = []
                if "KULLANILABILIRLIK" in tnorm_w or "AVAILABILITY" in tnorm_w or "TESLIMAT" in tnorm_w:
                    candidate_btns.extend([f"{wnd_name}/tbar[0]/btn[18]", f"{wnd_name}/tbar[1]/btn[18]", f"{wnd_name}/tbar[0]/btn[8]", f"{wnd_name}/usr/btnPB_WEITER"])

                if same_popup_attempt == 1:
                    candidate_btns.extend([f"{wnd_name}/tbar[0]/btn[0]", f"{wnd_name}/usr/btnSPOP-OPTION1", f"{wnd_name}/usr/btnBUTTON_1", f"{wnd_name}/tbar[0]/btn[8]"])
                elif same_popup_attempt == 2:
                    candidate_btns.extend([f"{wnd_name}/tbar[0]/btn[8]", f"{wnd_name}/usr/btnSPOP-OPTION2", f"{wnd_name}/usr/btnBUTTON_2", f"{wnd_name}/tbar[0]/btn[0]"])
                else:
                    candidate_btns.extend([f"{wnd_name}/tbar[0]/btn[12]", f"{wnd_name}/usr/btnSPOP-OPTION2"])

                for btn_id in candidate_btns:
                    try:
                        btn_obj = session.findById(btn_id)
                        TELEMETRY.record_popup(w, wnd_name, btn_id, adim)
                        btn_obj.press()
                        progressed = True
                        if title_w:
                            notlar.append(f"Popup geçildi: {title_w}")
                        time.sleep(0.28)
                        break
                    except Exception:
                        continue

                if not progressed:
                    vkey = 0 if same_popup_attempt == 1 else (8 if same_popup_attempt == 2 else 12)
                    TELEMETRY.record_popup(w, wnd_name, f"{wnd_name}.sendVKey({vkey})", adim)
                    w.sendVKey(vkey)
                    progressed = True
                    time.sleep(0.28)

                TELEMETRY.record_sbar(session, f"{adim} ({wnd_name})")
                break
            except Exception:
                continue
        if progressed:
            continue

        atp_now, title0, atp_sig = is_atp_screen(session)
        if atp_now:
            if atp_sig == last_atp_sig:
                same_atp_attempt += 1
            else:
                last_atp_sig = atp_sig
                same_atp_attempt = 1

            used_action = _resolve_atp_screen_step(session, same_atp_attempt)
            TELEMETRY.popuplar.append({
                "adim": adim,
                "pencere": f"wnd[0] (ATP Deneme #{same_atp_attempt})",
                "baslik": title0 or "Kullanılabilirlik Kontrolü (ATP)",
                "metin": f"Kullanılabilirlik kontrolü ekranı geçildi ({used_action})",
                "icerik": f"Kullanılabilirlik kontrolü ekranı geçildi ({used_action})",
                "butonlar": [],
                "aksiyon": used_action,
            })
            notlar.append(f"Kullanılabilirlik kontrolü (ATP) geçildi [{used_action}].")
            time.sleep(0.35)
            TELEMETRY.record_sbar(session, f"{adim} (ATP #{same_atp_attempt})")
            if same_atp_attempt >= 5:
                break
            continue
        else:
            last_atp_sig = ""
            same_atp_attempt = 0

        stype = status_type(session)
        if stype == "W":
            stxt = status_text(session)
            TELEMETRY.record_sbar(session, f"{adim} (SAP Uyarı W)")
            session.findById("wnd[0]").sendVKey(0)
            notlar.append(f"SAP uyarısı geçildi: {stxt}")
            time.sleep(0.25)
            TELEMETRY.record_sbar(session, f"{adim} (Uyarı Sonrası)")
            continue

        break

    TELEMETRY.record_sbar(session, adim or "Kontrol Tamam")
    return notlar


# =====================================================================
#  SAP F4 'MÜŞTERİLER (GENEL)' -> 'AD' ARAMA ÇÖZÜCÜSÜ
# =====================================================================
def _close_f4_windows(session) -> None:
    for wname in ("wnd[2]", "wnd[1]"):
        for _ in range(2):
            try:
                w = session.findById(wname)
                try:
                    session.findById(f"{wname}/tbar[0]/btn[12]").press()
                except Exception:
                    try:
                        w.close()
                    except Exception:
                        w.sendVKey(12)
                time.sleep(0.2)
            except Exception:
                break


def _build_ad_candidates(customer_name: str, max_len: int = 25) -> list[str]:
    max_len = max(10, min(int(max_len or 25), 35))
    usable = max_len - 1
    clean = re.sub(r"[#*?\"']+", " ", str(customer_name or ""))
    clean = re.sub(r"\s+", " ", clean).strip(" ,;-/")
    if not clean:
        return []

    stop_words = {
        "VE", "SAN", "SAN.", "TIC", "TIC.", "TİC", "TİC.", "AS", "A.S", "A.S.", "A.Ş.", "A.Ş",
        "LTD", "LTD.", "STI", "ŞTİ", "ŞTİ.", "INC", "INC.", "LLC", "SDN", "BHD", "S.R.O", "S.R.O.", "TC", "T.C", "T.C.",
    }
    raw_words = [w.strip(".,;-/") for w in clean.split() if w.strip(".,;-/")]
    sig_words = [w for w in raw_words if tr_upper(w) not in stop_words and len(w) >= 2] or [w for w in raw_words if len(w) >= 2]

    candidates: list[str] = []

    def add(pat: str) -> None:
        pat = pat.strip()
        if pat and pat != "*" and len(pat) <= max_len and pat not in candidates:
            candidates.append(pat)

    prefix = clean[:usable].rstrip()
    if prefix:
        add(f"{prefix}*")
        add(f"{tr_upper(prefix)}*")
        if prefix.upper() != tr_upper(prefix):
            add(f"{prefix.upper()}*")

    if len(sig_words) >= 2:
        two_w = f"{sig_words[0]} {sig_words[1]}"[:usable].rstrip()
        add(f"{two_w}*")
        two_wild = f"*{sig_words[0]}*{sig_words[1]}*"
        if len(two_wild) <= max_len:
            add(two_wild)

    if sig_words:
        w0 = sig_words[0][: max(3, usable - 1)]
        add(f"{w0}*")
        if len(w0) + 2 <= max_len:
            add(f"*{w0}*")
        w0_tr = tr_upper(w0)
        if len(w0_tr) + 2 <= max_len:
            add(f"*{w0_tr}*")

    return candidates


def _find_ad_input_in_f4(w1):
    """
    SAP F4 'Müşteriler (genel)' penceresinde (SAPLSDH4:0220):
    1. satır (index 0: txtG_SELFLD_TAB-LOW[0,24] = Arama kavramı) DEĞİL,
    4. satırdaki (index 3: txtG_SELFLD_TAB-LOW[3,24] = 'Ad') kutusunu bulur ve diğer satırları temizler!
    """
    ctrls = collect_controls(w1, max_depth=10)
    # (screen_top, first_idx, second_idx, ctrl)
    low_fields: list[tuple[int, int, int, object]] = []
    labels: list[tuple[int, str]] = []

    for c in ctrls:
        try:
            cid = str(getattr(c, "Id", "") or "")
            cname = str(getattr(c, "Name", "") or "").upper()
            ctype = str(getattr(c, "Type", "") or "")
            top = int(getattr(c, "ScreenTop", 0) or 0)

            if "G_SELFLD_TAB-LOW" in cname:
                m = re.search(r"\[(\d+),\s*(\d+)\]$", cid)
                idx1 = int(m.group(1)) if m else 99
                idx2 = int(m.group(2)) if m else 99
                low_fields.append((top, idx1, idx2, c))
            elif ctype == "GuiLabel":
                txt = str(getattr(c, "Text", "") or "").strip().rstrip(":")
                if txt:
                    labels.append((top, txt))
        except Exception:
            continue

    if not low_fields:
        return None

    # Ekran Y koordinatı varsa Y'ye göre, yoksa SAP'nin G_SELFLD_TAB-LOW[satır_no, 24] indeksine göre yukarıdan aşağı sırala
    has_distinct_tops = len({x[0] for x in low_fields if x[0] > 0}) >= 2
    if has_distinct_tops:
        low_fields.sort(key=lambda x: (x[0], x[1], x[2]))
    else:
        low_fields.sort(key=lambda x: (x[1], x[2]))

    # Önce TÜM arama satırlarını (özellikle 1. satır 'Arama kavramı'nı!) temizle
    for _, _, _, fobj in low_fields:
        try:
            if getattr(fobj, "Changeable", True) and str(getattr(fobj, "Text", "") or ""):
                fobj.text = ""
        except Exception:
            pass

    # 1. Öncelik: Doğrudan 4. satır ID'si -> txtG_SELFLD_TAB-LOW[3,24] (0-tabanlı 3 = 4. satır 'Ad')
    for _, idx1, _, fobj in low_fields:
        if idx1 == 3:
            return fobj

    # 2. Öncelik: Aynı ScreenTop hizasında 'Ad' / 'Name' etiketi olan satır (Arama kavramı hariç!)
    if has_distinct_tops:
        for f_top, _, _, fobj in low_fields:
            row_lbls = [lbl.lower() for l_top, lbl in labels if l_top > 0 and abs(l_top - f_top) <= 6]
            if any(
                (lbl in ("ad", "ad 1", "name", "name 1", "müşteri adı") or (lbl.startswith("ad") and not lbl.startswith("ara") and not lbl.startswith("adr")))
                for lbl in row_lbls
            ):
                return fobj

    # 3. Öncelik: Yukarıdan aşağı 4. kutu (index 3)
    if len(low_fields) >= 4:
        return low_fields[3][3]

    return low_fields[-1][3]


def _select_best_f4_hit(session, customer_name: str) -> str:
    target_norm = norm_compare(customer_name)
    target_tokens = [t for t in target_norm.split() if len(t) >= 2]

    def score_text(candidate_txt: str) -> int:
        cn = norm_compare(candidate_txt)
        if not cn:
            return 0
        sc = 0
        if target_norm and cn.startswith(target_norm[:20]):
            sc += 100
        elif target_norm[:12] and target_norm[:12] in cn:
            sc += 60
        for tok in target_tokens:
            if tok in cn:
                sc += 15
        return sc

    try:
        w1 = session.findById("wnd[1]")
    except Exception:
        return "__AUTO_CLOSED__"

    ctrls = collect_controls(w1, max_depth=10)
    for c in ctrls:
        try:
            if "G_SELFLD_TAB-LOW" in str(getattr(c, "Name", "") or "").upper():
                return ""
        except Exception:
            continue

    for c in ctrls:
        try:
            if is_alv_grid_control(c):
                row_count = int(getattr(c, "RowCount", 0))
                if row_count <= 0:
                    return ""
                cols = extract_grid_columns(c)
                best_row = 0
                best_score = -1
                best_kunnr = ""
                for r in range(min(row_count, 40)):
                    vals = []
                    row_kunnr = ""
                    for col in cols:
                        try:
                            v = str(c.GetCellValue(r, col) or "").strip()
                        except Exception:
                            v = ""
                        if v:
                            vals.append(v)
                            v_clean = v.lstrip("0") or v
                            if ("KUNNR" in col.upper() or v.isdigit()) and 4 <= len(v_clean) <= 10 and v.isdigit():
                                row_kunnr = v_clean
                    sc = score_text(" ".join(vals))
                    if sc > best_score:
                        best_score = sc
                        best_row = r
                        best_kunnr = row_kunnr
                c.currentCellRow = best_row
                c.selectedRows = str(best_row)
                try:
                    c.doubleClickCurrentCell()
                except Exception:
                    session.findById("wnd[1]/tbar[0]/btn[0]").press()
                time.sleep(0.35)
                return best_kunnr or "__SELECTED__"
        except Exception:
            continue

    rows_map: dict[int, list[tuple[int, object, str]]] = {}
    for c in ctrls:
        try:
            if str(getattr(c, "Type", "") or "") != "GuiLabel":
                continue
            cid = str(getattr(c, "Id", "") or "")
            m = re.search(r"/lbl\[(\d+),\s*(\d+)\]$", cid)
            if not m:
                continue
            col_idx, row_idx = int(m.group(1)), int(m.group(2))
            txt = str(getattr(c, "Text", "") or "").strip()
            if txt:
                rows_map.setdefault(row_idx, []).append((col_idx, c, txt))
        except Exception:
            continue

    if rows_map:
        sorted_rows = sorted(rows_map.keys())
        header_row = -1
        kunnr_col = -1
        for r_idx in sorted_rows[:4]:
            items = sorted(rows_map[r_idx], key=lambda x: x[0])
            joined_low = " ".join(x[2].lower() for x in items)
            if "müşteri" in joined_low or "ad 1" in joined_low or "arama" in joined_low or "customer" in joined_low:
                header_row = r_idx
                for col_i, _, t_i in items:
                    if "müşteri" in t_i.lower() or "customer" in t_i.lower():
                        kunnr_col = col_i
                break

        data_rows: list[tuple[int, list[tuple[int, object, str]]]] = []
        for r_idx in sorted_rows:
            if r_idx <= header_row:
                continue
            items = sorted(rows_map[r_idx], key=lambda x: x[0])
            joined = " ".join(x[2] for x in items).strip()
            if not joined or set(joined) <= {"-", "_", "=", " "}:
                continue
            data_rows.append((r_idx, items))

        if data_rows:
            best_items = data_rows[0][1]
            best_score = -1
            for _, items in data_rows:
                sc = score_text(" ".join(x[2] for x in items))
                if sc > best_score:
                    best_score = sc
                    best_items = items

            extracted_kunnr = ""
            for col_i, _, t_i in reversed(best_items):
                t_clean = t_i.strip()
                if t_clean.isdigit() and 4 <= len(t_clean) <= 10:
                    if kunnr_col < 0 or abs(col_i - kunnr_col) <= 6:
                        extracted_kunnr = t_clean
                        break
            if not extracted_kunnr:
                for _, _, t_i in reversed(best_items):
                    if t_i.strip().isdigit() and 5 <= len(t_i.strip()) <= 10:
                        extracted_kunnr = t_i.strip()
                        break

            focus_lbl = best_items[0][1]
            try:
                focus_lbl.setFocus()
                try:
                    focus_lbl.caretPosition = 0
                except Exception:
                    pass
                session.findById("wnd[1]").sendVKey(2)
                time.sleep(0.35)
            except Exception:
                pass

            try:
                session.findById("wnd[1]")
                session.findById("wnd[1]/tbar[0]/btn[0]").press()
                time.sleep(0.3)
            except Exception:
                pass

            return extracted_kunnr or "__SELECTED__"

    return ""


def resolve_customer_via_f4(session, field_id: str, customer_name: str) -> str:
    candidates = _build_ad_candidates(customer_name, max_len=25)
    if not candidates:
        return ""

    try:
        _close_f4_windows(session)
        fld = session.findById(field_id)
        if getattr(fld, "Changeable", True):
            fld.text = ""
        fld.setFocus()
        session.findById("wnd[0]").sendVKey(4)
        time.sleep(0.5)

        w1 = session.findById("wnd[1]")
        if _find_ad_input_in_f4(w1) is None:
            try:
                w1.sendVKey(19)
                time.sleep(0.35)
                w1 = session.findById("wnd[1]")
            except Exception:
                pass

        for c in collect_controls(w1):
            try:
                if str(getattr(c, "Type", "") or "") == "GuiTab":
                    ttxt = str(getattr(c, "Text", "") or "").strip()
                    tl = ttxt.lower()
                    if ttxt.startswith("A:") or "genel" in tl or "general" in tl:
                        c.select()
                        time.sleep(0.25)
                        break
            except Exception:
                continue
        else:
            for tab_id in ("wnd[1]/usr/tabsG_SELONETABSTRIP/tabpTAB001", "wnd[1]/usr/tabsG_SELONETABSTRIP/tabpTAB01"):
                try:
                    session.findById(tab_id).select()
                    time.sleep(0.25)
                    break
                except Exception:
                    continue

        for cand in candidates:
            try:
                w1 = session.findById("wnd[1]")
            except Exception:
                break

            ad_input = _find_ad_input_in_f4(w1)
            if ad_input is None:
                break

            max_len = int(getattr(ad_input, "MaxLength", 25) or 25)
            val_to_write = cand[:max_len] if max_len > 0 else cand[:25]

            try:
                ad_input.setFocus()
                ad_input.text = val_to_write
            except Exception:
                continue

            if not str(getattr(ad_input, "Text", "") or "").strip():
                continue

            try:
                session.findById("wnd[1]/tbar[0]/btn[0]").press()
            except Exception:
                w1.sendVKey(0)
            time.sleep(0.55)

            no_hit = False
            try:
                w2 = session.findById("wnd[2]")
                TELEMETRY.record_popup(w2, "wnd[2]", "wnd[2]/tbar[0]/btn[0]", f"F4 Ad Arama ({val_to_write})")
                try:
                    session.findById("wnd[2]/tbar[0]/btn[0]").press()
                except Exception:
                    w2.sendVKey(0)
                time.sleep(0.25)
                no_hit = True
            except Exception:
                pass

            TELEMETRY.record_sbar(session, f"F4 Ad Arama ({val_to_write})")
            sbar_low = status_text(session).lower()
            if no_hit or any(k in sbar_low for k in ("bulunamadı", "no values", "seçim için değer yok", "no entries")):
                continue

            picked = _select_best_f4_hit(session, customer_name)
            if not picked:
                continue

            _close_f4_windows(session)

            resolved = str(session.findById(field_id).text or "").strip()
            if resolved and resolved != customer_name:
                return resolved.lstrip("0") or resolved

            if picked not in ("", "__AUTO_CLOSED__", "__SELECTED__") and picked.isdigit():
                session.findById(field_id).text = picked
                return picked.lstrip("0") or picked

        _close_f4_windows(session)
        return ""
    except Exception as e:
        log(f"WARN: F4 müşteri arama hatası ({customer_name}): {e}")
        _close_f4_windows(session)
        return ""


# =====================================================================
#  SAP GUI OTURUM BAĞLANTISI & VA01 KALEM TABLOSU YARDIMCILARI
# =====================================================================
def find_open_logged_in_session(application):
    try:
        for c_idx in range(application.Children.Count):
            conn = application.Children(c_idx)
            for s_idx in range(conn.Children.Count):
                sess = conn.Children(s_idx)
                try:
                    sess.findById("wnd[0]/usr/txtRSYST-BNAME")
                except Exception:
                    return sess
    except Exception:
        pass
    return None


def get_or_open_session(cfg: dict):
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except ImportError:
        user_error("setup", "Python ortamında 'pywin32' (win32com) kurulu değil. Kurmak için: pip install pywin32")
        sys.exit(2)

    pythoncom.CoInitialize()
    reuse = bool(cfg.get("reuseOpenSession", True))
    user = str(cfg.get("sapUser") or "").strip()
    password = str(cfg.get("sapPassword") or "")
    connection_name = str(cfg.get("sapConnection") or "KKP CANLI").strip()
    mandt = str(cfg.get("sapClient") or "500").strip()
    lang = str(cfg.get("sapLanguage") or "TR").strip()
    sap_logon_path = str(cfg.get("sapLogonPath") or r"C:\Program Files (x86)\SAP\FrontEnd\SAPgui\saplogon.exe").strip()

    if reuse:
        try:
            sap_gui = win32com.client.GetObject("SAPGUI")
            app = sap_gui.GetScriptingEngine
            existing = find_open_logged_in_session(app)
            if existing is not None:
                log("INFO: Açık SAP GUI oturumu bulundu ve kullanılıyor.")
                return existing
        except Exception:
            pass

    if not user or not password:
        user_error("auth", "Açık bir SAP GUI oturumu bulunamadı. Lütfen SAP kullanıcı adı ve şifrenizi girin (veya önce SAP Logon ile giriş yapın).")
        sys.exit(3)

    if sap_logon_path and os.path.exists(sap_logon_path):
        subprocess.Popen([sap_logon_path])

    sap_gui = None
    for _ in range(24):
        try:
            sap_gui = win32com.client.GetObject("SAPGUI")
            break
        except Exception:
            time.sleep(0.5)

    if sap_gui is None:
        user_error("gui", "SAPGUI COM nesnesi alınamadı. SAP GUI kurulu ve Scripting açık mı?")
        sys.exit(4)

    try:
        app = sap_gui.GetScriptingEngine
        conn = app.OpenConnection(connection_name, True)
        session = conn.Children(0)
    except Exception as e:
        user_error("gui", f"'{connection_name}' bağlantısı açılamadı: {e}")
        sys.exit(4)

    try:
        session.findById("wnd[0]/usr/txtRSYST-MANDT").text = mandt
        session.findById("wnd[0]/usr/txtRSYST-BNAME").text = user
        session.findById("wnd[0]/usr/pwdRSYST-BCODE").text = password
        session.findById("wnd[0]/usr/txtRSYST-LANGU").text = lang
        session.findById("wnd[0]").sendVKey(0)
    except Exception as e:
        user_error("auth", f"SAP giriş ekranı doldurulamadı: {e}")
        sys.exit(3)

    deadline = time.time() + 25.0
    while time.time() < deadline:
        try:
            opt = session.findById("wnd[1]/usr/radMULTI_LOGON_OPT2")
            opt.select()
            session.findById("wnd[1]/tbar[0]/btn[0]").press()
            time.sleep(0.6)
        except Exception:
            pass

        sbar = status_text(session).lower()
        if any(k in sbar for k in ("parola", "password", "şifre", "logon failed", "oturum açılamadı")):
            user_error("auth", f"SAP giriş hatası: {status_text(session)}")
            sys.exit(3)

        try:
            session.findById("wnd[0]/usr/txtRSYST-BNAME")
            time.sleep(0.4)
        except Exception:
            break

    dismiss_popups_and_atp(session, max_steps=5, adim="Oturum Açılışı")
    return session


def find_item_table(session):
    table_ids = [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/subSUBSCREEN_TC:SAPMV45A:4900/tblSAPMV45ATCTRL_U_ERF_AUFTRAG",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02/ssubSUBSCREEN_BODY:SAPMV45A:4401/subSUBSCREEN_TC:SAPMV45A:4900/tblSAPMV45ATCTRL_U_ERF_AUFTRAG",
    ]
    for tid in table_ids:
        try:
            tbl = session.findById(tid)
            col_map: dict[str, str] = {}
            col_count = int(getattr(tbl.Columns, "Count", 0))
            for c_idx in range(col_count):
                try:
                    cell = tbl.GetCell(0, c_idx)
                    cname = str(getattr(cell, "Name", "") or "").upper()
                    cid = str(getattr(cell, "Id", "") or "")
                    if cname and cid and cname not in col_map:
                        tpl = re.sub(r"\[(\d+),\s*0\]$", r"[\1,{row}]", cid)
                        col_map[cname] = tpl
                except Exception:
                    continue
            return tbl, tid, col_map
        except Exception:
            continue
    return None, "", {}


def set_table_cell(session, col_map: dict[str, str], field_names: list[str], row_in_page: int, val: str) -> bool:
    if val is None or str(val).strip() == "":
        return False
    v = str(val).strip()
    for fname in field_names:
        tpl = col_map.get(fname.upper())
        if not tpl:
            continue
        cell_id = tpl.replace("{row}", str(row_in_page))
        try:
            cell = session.findById(cell_id)
            if getattr(cell, "Changeable", True):
                cell.text = v
                return True
        except Exception:
            continue
    return False


def read_table_cell_text(session, col_map: dict[str, str], field_names: list[str], row_in_page: int) -> str:
    for fname in field_names:
        tpl = col_map.get(fname.upper())
        if not tpl:
            continue
        cell_id = tpl.replace("{row}", str(row_in_page))
        try:
            cell = session.findById(cell_id)
            return str(getattr(cell, "Text", "") or "").strip()
        except Exception:
            continue
    return ""


def return_to_va01_overview(session) -> None:
    """Alt ekranlardan (Eksiklik günlüğü / Başlık detay / Muhataplar) KAYDETMEDEN VA01 Genel Bakış ekranına döner."""
    for _ in range(6):
        try:
            # Durum çubuğunda E mesajı ekranı kilitliyorsa önce Enter ile kilidi kaldır
            if status_type(session) == "E":
                session.findById("wnd[0]").sendVKey(0)
                time.sleep(0.25)

            tbl, _, _ = find_item_table(session)
            if tbl is not None:
                return

            w0_title = norm_compare(str(getattr(session.findById("wnd[0]"), "Text", "") or ""))
            if "GENEL BAKIS" in w0_title or "OVERVIEW" in w0_title:
                for tab_id in ("wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01", "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02"):
                    try:
                        session.findById(tab_id).select()
                        time.sleep(0.2)
                        break
                    except Exception:
                        continue
                return

            dismiss_popups_and_atp(session, max_steps=4, adim="Genel Bakışa Dönüş")
            session.findById("wnd[0]").sendVKey(3)
            time.sleep(0.35)

            try:
                w1 = session.findById("wnd[1]")
                w1_norm = norm_compare(" ".join(str(getattr(c, "Text", "") or "") for c in collect_controls(w1, max_depth=4)))
                if any(k in w1_norm for k in ("KAYDEDILSIN", "SAVE", "CIKILSIN", "IPTAL")):
                    TELEMETRY.record_popup(w1, "wnd[1]", "İptal (Veriyi Koru)", "Genel Bakışa Dönüş")
                    for cancel_id in ("wnd[1]/usr/btnSPOP-OPTION_CAN", "wnd[1]/tbar[0]/btn[12]", "wnd[1]/usr/btnSPOP-OPTION2"):
                        try:
                            session.findById(cancel_id).press()
                            break
                        except Exception:
                            continue
                    return
            except Exception:
                pass
        except Exception:
            break


def ensure_va01_item_table(session):
    if status_type(session) == "E":
        try:
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.25)
        except Exception:
            pass

    tbl, tbl_id, col_map = find_item_table(session)
    if tbl is not None:
        return tbl, tbl_id, col_map

    dismiss_popups_and_atp(session, max_steps=10, adim="Kalem Tablosuna Dönüş")
    return_to_va01_overview(session)
    return find_item_table(session)


def find_next_empty_item_row(session, start_scroll_hint: int = 0) -> tuple[object | None, dict[str, str], int, int]:
    tbl, _, col_map = ensure_va01_item_table(session)
    if tbl is None:
        return None, {}, -1, -1

    vis_rows = max(1, int(getattr(tbl, "VisibleRowCount", 10)))
    cur_pos = max(0, start_scroll_hint)

    for _ in range(25):
        try:
            if int(getattr(tbl.verticalScrollbar, "position", 0)) != cur_pos:
                tbl.verticalScrollbar.position = cur_pos
                time.sleep(0.18)
                tbl, _, col_map = find_item_table(session)
                if tbl is None:
                    break
        except Exception:
            pass

        for r in range(vis_rows):
            if read_table_cell_text(session, col_map, ["RV45A-MABNR"], r) == "":
                return tbl, col_map, r, cur_pos + r

        cur_pos += max(1, vis_rows - 2)

    return tbl, col_map, 0, cur_pos


def locate_entered_item_row(session, malz_target: str, abs_row_hint: int) -> tuple[object | None, dict[str, str], int]:
    tbl, _, col_map = ensure_va01_item_table(session)
    if tbl is None:
        return None, {}, -1

    vis_rows = max(1, int(getattr(tbl, "VisibleRowCount", 10)))
    scroll_target = max(0, abs_row_hint - max(1, vis_rows // 2))
    try:
        if int(getattr(tbl.verticalScrollbar, "position", 0)) != scroll_target:
            tbl.verticalScrollbar.position = scroll_target
            time.sleep(0.18)
            tbl, _, col_map = find_item_table(session)
    except Exception:
        scroll_target = 0

    if tbl is None:
        return None, {}, -1

    target_norm = norm_compare(malz_target).lstrip("0")
    expected_in_page = max(0, min(vis_rows - 1, abs_row_hint - int(getattr(tbl.verticalScrollbar, "position", 0))))

    cur_mat = norm_compare(read_table_cell_text(session, col_map, ["RV45A-MABNR"], expected_in_page)).lstrip("0")
    if cur_mat and (cur_mat == target_norm or target_norm in cur_mat or cur_mat in target_norm):
        return tbl, col_map, expected_in_page

    matched_r = -1
    for r in range(vis_rows):
        m_txt = norm_compare(read_table_cell_text(session, col_map, ["RV45A-MABNR"], r)).lstrip("0")
        if m_txt and (m_txt == target_norm or target_norm in m_txt or m_txt in target_norm):
            matched_r = r
    return tbl, col_map, (matched_r if matched_r >= 0 else expected_in_page)


def make_result(
    session,
    ok: bool,
    mesaj: str,
    doldurulan: list[str],
    uyarilar: list[str],
    hata_kodu: str | None = None,
    python_hatasi: str | None = None,
) -> dict:
    return {
        "ok": ok,
        "kaydedildiMi": False,
        "hataKodu": hata_kodu,
        "mesaj": mesaj,
        "doldurulan": doldurulan,
        "uyarilar": uyarilar,
        "sapDurumCubugu": status_text(session) if session is not None else "",
        "sapDurumTipi": status_type(session) if session is not None else "",
        "popuplar": TELEMETRY.popuplar,
        "sistemMesajlari": TELEMETRY.sistem_mesajlari,
        "eksiklikGunlugu": {
            "kontrolEdildi": TELEMETRY.eksiklik_kontrol_edildi,
            "belgeTam": TELEMETRY.eksiklik_kontrol_edildi and len(TELEMETRY.eksiklik_kalan) == 0,
            "ilkTespit": [{k: v for k, v in r.items() if k != "_sig"} for r in TELEMETRY.eksiklik_ilk],
            "otomatikGiderilen": TELEMETRY.eksiklik_giderilen,
            "kalanEksikler": TELEMETRY.eksiklik_kalan,
        },
        "ekranSnapshot": capture_screen_snapshot(session) if session is not None else {},
        "pythonHatasi": python_hatasi,
    }
