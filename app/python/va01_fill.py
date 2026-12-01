# -*- coding: utf-8 -*-
"""
UGES SD Kontrol — KKP CANLI SAP GUI VA01 Tam Otomatik Alan Doldurucu & Eksiklik Günlüğü Çözücü (ASLA KAYDETMEZ!)
=================================================================================================================
Çalışma Sırası (ÖNCE TÜM BAŞLIK VERİLERİ -> EN SON KALEM VERİLERİ + TAM ATP ÇÖZÜCÜ):
1. /nVA01 Başlangıç Ekranı: Sipariş Türü, Satış Org, Dağıtım Kanalı, Bölüm, Satış Bürosu, Satış Grubu -> Enter
2. ÖNCE BAŞLIK — Muhatap Çözümleme:
   - Sipariş Veren ve Malı Teslim Alan sayısal kod ise (örn: 601607) doğrudan yazar; metin/firma adı ise SAP F4 'Ad' alanından arayıp kodu seçer -> Enter.
3. ÖNCE BAŞLIK — Tüm Başlık & Satış/Ticari/Sözleşme Alanları + Başlık Eksiklik Günlüğü (=AUFB):
   - SAS No, SAS Tarihi, İstenen Teslim Tarihi, Belge Para Birimi, Sözleşme Başlangıç/Bitiş, Ödeme Koşulu, Incoterms (Kod + Yer), Sipariş Nedeni -> Enter.
   - Genel Bakış'ta görünmeyen başlık alanlarını Başlık Detay (=KAUF) sekmelerinden tamamlar.
   - Kalemlere geçmeden ÖNCE Başlık Eksiklik Günlüğünü (=AUFB) çalıştırıp başlık eksiklerini %100 kapatır ve Genel Bakış'a döner.
4. EN SON KALEMLER — Tek Tek Satır Girişi & Gelişmiş Kullanılabilirlik Kontrolü (ATP / SAPLATPC) Çözücü:
   - Başlık tamamen bittikten sonra en son kalemler tek tek boş satır bulunarak girilir (BOM patlamasında satır kaymasını önler).
   - Her kalemde çıkan Kullanılabilirlik Kontrolü (SAPLATPC / SAPLATP4 / Malzeme kullanılabilirliği / Teslimat önerisi) ekranlarını çok aşamalı stratejiyle (Devam F8 / Teslimat Önerisi / Bir Defada / Tam Teslimat / Geri F3) takılmadan geçer!
   - Ardından aynı kalem satırına Birim Fiyat, PB ve PYP Öğesi yazılır.
5. Son Eksiklik Günlüğü (=AUFB): Kalemler sonrası kalan eksikleri de tamamlar ve Genel Bakış'a döner.
6. Tüm popuplar, durum çubuğu (sbar) mesajları, ATP geçişleri ve eksiklik günlüğü RESULT_JSON içinde raporlanır.
7. KESİNLİKLE KAYDETMEZ (SAP Save / Ctrl+S tuşu hiçbir koşulda tetiklenmez); doldurulmuş VA01 ekranını açık bırakır!
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import traceback

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

try:
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore
except ImportError:
    print("USER_ERROR:setup|Python ortamında 'pywin32' (win32com) kurulu değil. Kurmak için: pip install pywin32", flush=True)
    sys.exit(2)


# =====================================================================
#  TELEMETRİ (POPUP, SİSTEM MESAJI, EKRAN SNAPSHOT VE EKSİKLİK GÜNLÜĞÜ)
# =====================================================================
class Va01Telemetry:
    def __init__(self) -> None:
        self.popuplar: list[dict] = []
        self.sistem_mesajlari: list[dict] = []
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
            for c in _collect_controls(wnd, max_depth=6):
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
            self.popuplar.append({
                "adim": adim,
                "pencere": wnd_name,
                "baslik": title,
                "icerik": " | ".join(texts)[:500],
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
            for c in _collect_controls(w, max_depth=7):
                if len(alanlar) >= 65:
                    break
                try:
                    ctype = str(getattr(c, "Type", "") or "")
                    if ctype not in ("GuiTextField", "GuiCTextField", "GuiComboBox", "GuiCheckBox", "GuiRadioButton", "GuiTableControl", "GuiGridView"):
                        continue
                    cid = str(getattr(c, "Id", "") or "")
                    # Tablo içindeki yüzlerce hücre yerine yalnızca 0. satırı özetle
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


def _tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def _norm_compare(s: str) -> str:
    t = _tr_upper(str(s or ""))
    for src, dst in (("İ", "I"), ("Ş", "S"), ("Ğ", "G"), ("Ü", "U"), ("Ö", "O"), ("Ç", "C")):
        t = t.replace(src, dst)
    return re.sub(r"[^A-Z0-9]+", " ", t).strip()


def set_if_exists(session, ids: list[str], val: str) -> bool:
    if val is None or str(val).strip() == "":
        return False
    v = str(val).strip()
    for fid in ids:
        try:
            obj = session.findById(fid)
            if not getattr(obj, "Changeable", True):
                continue
            ctype = str(getattr(obj, "Type", "") or "")
            if ctype == "GuiComboBox":
                try:
                    obj.key = v
                    return True
                except Exception:
                    v_norm = _norm_compare(v)
                    entries = getattr(obj, "Entries", None)
                    if entries is not None:
                        for e_idx in range(int(getattr(entries, "Count", 0))):
                            ent = entries.Item(e_idx)
                            ekey = str(getattr(ent, "Key", "") or "").strip()
                            eval_txt = str(getattr(ent, "Value", "") or "").strip()
                            if ekey.upper() == v.upper() or (v_norm and v_norm in _norm_compare(eval_txt)):
                                obj.key = ekey
                                return True
                continue
            max_l = int(getattr(obj, "MaxLength", 0) or 0)
            obj.text = v[:max_l] if max_l > 0 else v
            return True
        except Exception:
            continue
    return False


def format_sap_dec(val_str: str) -> str:
    """SAP TR ekranı için ondalık ayırıcıyı virgül yapar ('1128.50' -> '1128,50', '1128.0000' -> '1128')."""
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


def _is_atp_screen(session) -> tuple[bool, str, str]:
    """
    Mevcut wnd[0] ekranının SAP Kullanılabilirlik Kontrolü / Teslimat Önerisi (ATP) ekranı olup olmadığını
    Türkçe büyük/küçük İ-I duyarsız şekilde tespit eder ve (is_atp, title0, signature) döner.
    """
    try:
        prog = str(getattr(session.Info, "Program", "") or "").upper()
        scr = str(getattr(session.Info, "ScreenNumber", "") or "")
        w0 = session.findById("wnd[0]")
        title0 = str(getattr(w0, "Text", "") or "")
        tnorm = _norm_compare(title0)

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

        # Ekran içindeki tipik ATP kontrol isimlerini de kontrol et (başlık özelleştirilmiş olsa bile yakalar)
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
    SAP Kullanılabilirlik Kontrolü (SAPLATPC) ekranında takılı kalmamak için kademeli çözüm uygular:
      Deneme 1: tbar[1]/btn[8] ('Devam' / Continue) veya usr içindeki Devam/Teslimat Önerisi butonu veya F8 (sendVKey 8)
      Deneme 2: Stok=0 / kısmi stok durumunda 'Bir defada teslimat' (btn[6]), 'Tam teslimat' (btn[7]),
                'Teslimat önerisi' (btn[5]) veya ekrandaki aktif öneri butonları (BUT1/BUT2/PUSH1)
      Deneme 3: Hâlâ aynı ATP ekranındaysa F3 (Geri / sendVKey 3) ile kalemi koruyarak VA01 tablosuna dön
      Deneme 4+: F12 (İptal / sendVKey 12) ile ATP alt ekranından güvenli çık
    NOT: SAPLATPC ekranında sade Enter (sendVKey 0) ekranı kapatmayıp yeniden kontrol yaptığı için ASLA ilk tercih edilmez!
    """
    # Deneme 1: Standart 'Devam' / 'Teslimat önerisini devral' (F8 / btn[8])
    if same_atp_attempt <= 1:
        for btn_id in (
            "wnd[0]/tbar[1]/btn[8]",
            "wnd[0]/usr/btnPB_WEITER",
            "wnd[0]/tbar[1]/btn[5]",
        ):
            try:
                b = session.findById(btn_id)
                if getattr(b, "Changeable", True):
                    b.press()
                    return btn_id
            except Exception:
                continue

        # Kullanıcı alanındaki butonları metin/ipucu üzerinden tara
        try:
            usr = session.findById("wnd[0]/usr")
            for c in _collect_controls(usr, max_depth=4):
                if str(getattr(c, "Type", "") or "") != "GuiButton":
                    continue
                lbl = _norm_compare(f"{getattr(c, 'Text', '')} {getattr(c, 'Tooltip', '')} {getattr(c, 'Name', '')}")
                if any(k in lbl for k in ("DEVAM", "DEVRAL", "ONERISI", "WEITER", "CONTINUE", "COPY")):
                    cid = str(getattr(c, "Id", "") or "")
                    c.press()
                    return cid or "GuiButton(Devam)"
        except Exception:
            pass

        session.findById("wnd[0]").sendVKey(8)
        return "wnd[0].sendVKey(8) [F8-Devam]"

    # Deneme 2: Alternatif teslimat önerisi butonları (Bir defada / Tam teslimat / Öneri)
    if same_atp_attempt == 2:
        for btn_id in (
            "wnd[0]/tbar[1]/btn[6]",
            "wnd[0]/tbar[1]/btn[7]",
            "wnd[0]/tbar[1]/btn[5]",
            "wnd[0]/usr/btnBUT1",
            "wnd[0]/usr/btnBUT2",
            "wnd[0]/usr/btnBUT3",
            "wnd[0]/usr/btnPUSH1",
            "wnd[0]/tbar[0]/btn[0]",
        ):
            try:
                b = session.findById(btn_id)
                if getattr(b, "Changeable", True):
                    b.press()
                    return btn_id
            except Exception:
                continue

        try:
            usr = session.findById("wnd[0]/usr")
            for c in _collect_controls(usr, max_depth=4):
                if str(getattr(c, "Type", "") or "") == "GuiButton" and getattr(c, "Changeable", True):
                    cid = str(getattr(c, "Id", "") or "")
                    c.press()
                    return cid or "GuiButton(Alternatif)"
        except Exception:
            pass

    # Deneme 3: F3 (Back) — teyitsiz miktarla kalemi koruyarak VA01 Genel Bakış'a döner
    if same_atp_attempt == 3:
        try:
            session.findById("wnd[0]/tbar[0]/btn[3]").press()
            return "wnd[0]/tbar[0]/btn[3] [F3-Geri]"
        except Exception:
            session.findById("wnd[0]").sendVKey(3)
            return "wnd[0].sendVKey(3) [F3-Geri]"

    # Deneme 4+: F12 (Cancel ATP subscreen)
    try:
        session.findById("wnd[0]/tbar[0]/btn[12]").press()
        return "wnd[0]/tbar[0]/btn[12] [F12-ATP Çıkış]"
    except Exception:
        session.findById("wnd[0]").sendVKey(12)
        return "wnd[0].sendVKey(12) [F12-ATP Çıkış]"


def dismiss_popups_and_atp(session, max_steps: int = 30, adim: str = "") -> list[str]:
    """
    SAP VA01 Enter sonrası çıkan:
    0) wnd[2] ikincil bilgi/uyarı pencerelerini,
    1) wnd[1] Bilgi / Uyarı / Modal Kullanılabilirlik / Çizelge pencerelerini,
    2) wnd[0] Kullanılabilirlik Kontrolü (ATP - SAPLATPC / SAPLATP4 / Teslimat Önerisi) ekranlarını,
    3) Durum çubuğu sarı uyarılarını (W)
    kademeli stratejiyle (asla sonsuz döngüye girmeden) geçip VA01 ekranına döner.
    """
    notlar = []
    TELEMETRY.record_sbar(session, adim or "Enter Sonrası")

    last_popup_sig = ""
    same_popup_attempt = 0
    last_atp_sig = ""
    same_atp_attempt = 0

    for _ in range(max_steps):
        progressed = False

        # 0 & 1) wnd[2] ve wnd[1] modal popup kontrolü
        for wnd_name in ("wnd[2]", "wnd[1]"):
            try:
                w = session.findById(wnd_name)
                title_w = str(getattr(w, "Text", "") or "")
                tnorm_w = _norm_compare(title_w)
                popup_sig = f"{wnd_name}:{tnorm_w}"
                if popup_sig == last_popup_sig:
                    same_popup_attempt += 1
                else:
                    last_popup_sig = popup_sig
                    same_popup_attempt = 1

                # Eğer yanlışlıkla 'Belge kaydedilsin mi?' / 'Çıkılsın mı?' penceresi açıldıysa ASLA Evet/Kaydet deme, İptal et!
                w_body_norm = _norm_compare(
                    " ".join(str(getattr(c, "Text", "") or "") for c in _collect_controls(w, max_depth=3))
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

                candidate_btns = []
                if "KULLANILABILIRLIK" in tnorm_w or "AVAILABILITY" in tnorm_w or "TESLIMAT" in tnorm_w:
                    candidate_btns.extend([
                        f"{wnd_name}/tbar[0]/btn[8]",
                        f"{wnd_name}/usr/btnPB_WEITER",
                        f"{wnd_name}/usr/btnBUT1",
                    ])

                if same_popup_attempt == 1:
                    candidate_btns.extend([
                        f"{wnd_name}/tbar[0]/btn[0]",
                        f"{wnd_name}/usr/btnSPOP-OPTION1",
                        f"{wnd_name}/usr/btnBUTTON_1",
                        f"{wnd_name}/tbar[0]/btn[8]",
                    ])
                elif same_popup_attempt == 2:
                    candidate_btns.extend([
                        f"{wnd_name}/tbar[0]/btn[8]",
                        f"{wnd_name}/usr/btnSPOP-OPTION2",
                        f"{wnd_name}/usr/btnBUTTON_2",
                        f"{wnd_name}/tbar[0]/btn[0]",
                    ])
                else:
                    candidate_btns.extend([
                        f"{wnd_name}/tbar[0]/btn[12]",
                        f"{wnd_name}/usr/btnSPOP-OPTION2",
                    ])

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

        # 2) Tam Ekran Kullanılabilirlik Kontrolü (ATP - SAPLATPC / SAPLATP4 / Teslimat Önerisi)
        is_atp, title0, atp_sig = _is_atp_screen(session)
        if is_atp:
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

        # 3) Durum çubuğunda sarı uyarı (W) bekliyorsa bir Enter daha gönder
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


def _collect_controls(root, out: list | None = None, depth: int = 0, max_depth: int = 9) -> list:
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
            _collect_controls(ch, out, depth + 1, max_depth)
        except Exception:
            continue
    return out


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
    sig_words = [w for w in raw_words if _tr_upper(w) not in stop_words and len(w) >= 2]
    if not sig_words:
        sig_words = [w for w in raw_words if len(w) >= 2]

    candidates: list[str] = []

    def add(pat: str) -> None:
        pat = pat.strip()
        if not pat or pat == "*" or len(pat) > max_len:
            return
        if pat not in candidates:
            candidates.append(pat)

    prefix = clean[:usable].rstrip()
    if prefix:
        add(f"{prefix}*")
        add(f"{_tr_upper(prefix)}*")
        if prefix.upper() != _tr_upper(prefix):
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
        w0_tr = _tr_upper(w0)
        if len(w0_tr) + 2 <= max_len:
            add(f"*{w0_tr}*")

    return candidates


def _find_ad_input_in_f4(w1):
    ctrls = _collect_controls(w1)
    low_fields: list[tuple[int, int, object]] = []
    labels_by_row: dict[int, list[str]] = {}

    for c in ctrls:
        try:
            cid = str(getattr(c, "Id", "") or "")
            cname = str(getattr(c, "Name", "") or "").upper()
            ctype = str(getattr(c, "Type", "") or "")
            m = re.search(r"\[(\d+),\s*(\d+)\]$", cid)
            if not m:
                continue
            col_idx, row_idx = int(m.group(1)), int(m.group(2))

            if "G_SELFLD_TAB-LOW" in cname:
                low_fields.append((row_idx, col_idx, c))
            elif ctype == "GuiLabel":
                txt = str(getattr(c, "Text", "") or "").strip().rstrip(":")
                if txt:
                    labels_by_row.setdefault(row_idx, []).append(txt)
        except Exception:
            continue

    if not low_fields:
        return None

    low_fields.sort(key=lambda x: (x[0], x[1]))

    for _, _, fobj in low_fields:
        try:
            if getattr(fobj, "Changeable", True) and str(getattr(fobj, "Text", "") or ""):
                fobj.text = ""
        except Exception:
            pass

    exact_ad_labels = {"ad", "ad 1", "name", "name 1", "müşteri adı", "firma adı"}
    for row_idx, _, fobj in low_fields:
        row_lbls = [lbl.lower() for lbl in labels_by_row.get(row_idx, [])]
        if any(lbl in exact_ad_labels for lbl in row_lbls):
            return fobj

    for row_idx, _, fobj in low_fields:
        row_lbls = [lbl.lower() for lbl in labels_by_row.get(row_idx, [])]
        if any(lbl.startswith("ad") and not lbl.startswith("ara") and not lbl.startswith("adr") for lbl in row_lbls):
            return fobj

    for row_idx, _, fobj in low_fields:
        if row_idx == 3:
            return fobj

    return low_fields[0][2]


def _select_best_f4_hit(session, customer_name: str) -> str:
    target_norm = _norm_compare(customer_name)
    target_tokens = [t for t in target_norm.split() if len(t) >= 2]

    def score_text(candidate_txt: str) -> int:
        cn = _norm_compare(candidate_txt)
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

    ctrls = _collect_controls(w1)

    for c in ctrls:
        try:
            if "G_SELFLD_TAB-LOW" in str(getattr(c, "Name", "") or "").upper():
                return ""
        except Exception:
            continue

    for c in ctrls:
        try:
            if str(getattr(c, "Type", "") or "") == "GuiGridView":
                row_count = int(getattr(c, "RowCount", 0))
                if row_count <= 0:
                    return ""
                raw_cols = str(getattr(c, "ColumnOrder", "") or "")
                cols = [col.strip() for col in raw_cols.replace(";", "\t").split("\t") if col.strip()]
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
                            if ("KUNNR" in col.upper() or v.isdigit()) and 4 <= len(v) <= 10 and v.isdigit():
                                row_kunnr = v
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

        for c in _collect_controls(w1):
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
            for tab_id in (
                "wnd[1]/usr/tabsG_SELONETABSTRIP/tabpTAB001",
                "wnd[1]/usr/tabsG_SELONETABSTRIP/tabpTAB01",
            ):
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
                log(f"WARN: F4 penceresinde 'Ad' alanı bulunamadı ({customer_name}).")
                break

            max_len = int(getattr(ad_input, "MaxLength", 25) or 25)
            val_to_write = cand[:max_len] if max_len > 0 else cand[:25]

            try:
                ad_input.setFocus()
                ad_input.text = val_to_write
            except Exception as ex_w:
                log(f"WARN: 'Ad' alanına '{val_to_write}' yazılamadı: {ex_w}")
                continue

            written_now = str(getattr(ad_input, "Text", "") or "").strip()
            if not written_now:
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
                log(f"INFO: F4 'Ad' ({val_to_write}) -> {resolved}")
                return resolved

            if picked not in ("", "__AUTO_CLOSED__", "__SELECTED__") and picked.isdigit():
                session.findById(field_id).text = picked
                log(f"INFO: F4 'Ad' listesinden doğrudan müşteri kodu aktarıldı ({val_to_write}) -> {picked}")
                return picked

        _close_f4_windows(session)
        return ""
    except Exception as e:
        log(f"WARN: F4 müşteri arama hatası ({customer_name}): {e}")
        _close_f4_windows(session)
        return ""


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
    """VA01 Satış / Kaleme Genel Bakış sekmesindeki kalem tablosunu ve kolon haritasını döner."""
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


# =====================================================================
#  SAP VA01 EKSİKLİK GÜNLÜĞÜ (=AUFB / DÜZENLE -> EKSİKLİK GÜNLÜĞÜ)
# =====================================================================
def _pick_ham_value(ham_dict: dict, keywords: tuple[str, ...]) -> str:
    if not isinstance(ham_dict, dict):
        return ""
    for k, v in ham_dict.items():
        if v is None:
            continue
        s = str(v).strip()
        if not s or s in ("-", "SS"):
            continue
        kn = _norm_compare(k).lower()
        if any(kw in kn for kw in keywords):
            return s
    return ""


def _resolve_value_for_sap_field(field_name: str, field_desc: str, kalem_hint: str, talep: dict, kalemler: list[dict]) -> str:
    """
    SAP Eksiklik Günlüğü 'Verileri tamamla' (F2) ile odaklanan teknik alan adı (örn: VBKD-BSTKD, VBAK-AUGRU,
    VBAP-WERKS, VBAP-PS_PSP_PNR, KOMV-KBETR vb.) veya Türkçe/İngilizce açıklaması için uygun değeri bulur.
    """
    fn = str(field_name or "").upper().strip()
    fd = _norm_compare(field_desc).lower()
    talep_ham = talep.get("hamVeri") if isinstance(talep.get("hamVeri"), dict) else {}

    # İlgili kalemi bul (varsa)
    target_item: dict = kalemler[0] if kalemler else {}
    kh = re.sub(r"\D+", "", str(kalem_hint or "")).lstrip("0")
    if kh and kalemler:
        for idx, k in enumerate(kalemler):
            kno = str(k.get("kalemNo") or "").strip().lstrip("0")
            if kno == kh or (kh.isdigit() and int(kh) in (idx + 1, (idx + 1) * 10)):
                target_item = k
                break
    item_ham = target_item.get("hamVeri") if isinstance(target_item.get("hamVeri"), dict) else {}

    # 1) Teknik SAP Alan Adı Eşleştirmeleri
    if "BSTKD" in fn:
        return str(talep.get("sasNo") or talep.get("belgeNo") or "PO").strip()
    if "BSTDK" in fn or "PRSDT" in fn:
        return str(talep.get("sasTarihi") or talep.get("istenenTeslimTarihi") or "").strip()
    if "KETDAT" in fn or "ETDAT" in fn:
        return str(target_item.get("teslimTarihi") or talep.get("istenenTeslimTarihi") or "").strip()
    if "ZTERM" in fn:
        return str(talep.get("odemeKosulu") or _pick_ham_value(talep_ham, ("odeme", "zterm")) or "0000").strip()
    if "INCO1" in fn:
        return str(talep.get("inco1") or "DAP").strip()
    if "INCO2" in fn:
        return str(talep.get("inco2") or "ASELSAN").strip()
    if "WAERK" in fn or "WAERS" in fn:
        return str(target_item.get("paraBirimi") or talep.get("paraBirimi") or "TRY").strip()
    if "AUGRU" in fn:
        return str(talep.get("siparisNedeni") or _pick_ham_value(talep_ham, ("siparis nedeni", "augru", "kategori")) or "001").strip()
    if "VKBUR" in fn:
        return str(talep.get("satisBurosu") or "").strip()
    if "VKGRP" in fn:
        return str(talep.get("satisGrubu") or "").strip()
    if "GUEBG" in fn or "VBEGDAT" in fn:
        return str(talep.get("sozlesmeBaslangic") or talep.get("sasTarihi") or "").strip()
    if "GUEEN" in fn or "VENDDAT" in fn:
        return str(talep.get("sozlesmeBitis") or talep.get("istenenTeslimTarihi") or "").strip()
    if "WERKS" in fn:
        uy = str(talep.get("uretimYeri") or "").strip()
        return uy if uy and uy != "9999" else "5100"
    if "VSTEL" in fn:
        sn = str(target_item.get("sevkiyatNoktasi") or "").strip()
        return sn if sn and sn != "9999" else "5100"
    if "PS_PSP_PNR" in fn or "PS_POSID" in fn:
        return str(target_item.get("pypOgesi") or _pick_ham_value(talep_ham, ("proje hesap", "pyp"))).strip()
    if "AUFNR" in fn:
        return str(target_item.get("icSiparis") or "").strip()
    if "KBETR" in fn or "NETPR" in fn:
        return format_sap_dec(str(target_item.get("birimFiyat") or ""))
    if "KWMENG" in fn:
        return format_sap_dec(str(target_item.get("miktar") or ""))
    if "VRKME" in fn:
        return str(target_item.get("olcuBirimi") or "ADT").strip()
    if "BRGEW" in fn or "NTGEW" in fn:
        return "1"

    # 2) Alan Açıklaması (Türkçe / İngilizce) Yedek Eşleştirmeleri
    if "sas num" in fd or "musteri referans" in fd or "po number" in fd:
        return str(talep.get("sasNo") or talep.get("belgeNo") or "").strip()
    if "sas tarih" in fd:
        return str(talep.get("sasTarihi") or "").strip()
    if "odeme kosul" in fd or "payment term" in fd:
        return str(talep.get("odemeKosulu") or "").strip()
    if "incoterm" in fd:
        return str(talep.get("inco2") if "2" in fd or "yer" in fd else (talep.get("inco1") or "")).strip()
    if "pyp" in fd or "wbs" in fd:
        return str(target_item.get("pypOgesi") or "").strip()
    if "fiyat" in fd or "net deger" in fd or "tutar" in fd:
        return format_sap_dec(str(target_item.get("birimFiyat") or ""))
    if "uretim yeri" in fd or "plant" in fd:
        uy = str(talep.get("uretimYeri") or "").strip()
        return uy if uy and uy != "9999" else "5100"
    if "sevkiyat nokta" in fd or "shipping point" in fd:
        sn = str(target_item.get("sevkiyatNoktasi") or "").strip()
        return sn if sn and sn != "9999" else "5100"

    return _pick_ham_value(item_ham, (fd[:10],)) if len(fd) >= 4 else ""


def _read_incompletion_rows(session) -> tuple[list[dict], object | None, str]:
    """
    Açık olan SAP Eksiklik Günlüğü ekranından (GuiTableControl, GuiGridView veya ABAP List)
    eksik satırları okur ve (rows, container_ctrl, container_kind) döner.
    """
    rows: list[dict] = []
    try:
        w0 = session.findById("wnd[0]/usr")
    except Exception:
        return rows, None, ""

    ctrls = _collect_controls(w0, max_depth=6)

    # 1) GuiTableControl (örn: tblSAPLV45TTCTRL_UV_ERFASSEN)
    for c in ctrls:
        try:
            if str(getattr(c, "Type", "") or "") == "GuiTableControl":
                cid = str(getattr(c, "Id", "") or "")
                if "ERF_AUFTRAG" in cid.upper():
                    # Hâlâ ana sipariş kalem tablosundaysak Eksiklik Günlüğü ekranı açılmamıştır!
                    continue
                vis_rows = int(getattr(c, "VisibleRowCount", 0) or 0)
                col_cnt = int(getattr(c.Columns, "Count", 0) or 0)
                for r in range(min(vis_rows, 30)):
                    vals: list[tuple[str, str]] = []
                    for col_i in range(col_cnt):
                        try:
                            cell = c.GetCell(r, col_i)
                            cn = str(getattr(cell, "Name", "") or "")
                            ct = str(getattr(cell, "Text", "") or "").strip()
                            if ct:
                                vals.append((cn, ct))
                        except Exception:
                            continue
                    if not vals:
                        continue
                    kalem_val = ""
                    tanim_val = ""
                    teknik_val = ""
                    for cn, ct in vals:
                        cnu = cn.upper()
                        if "POSNR" in cnu and not kalem_val:
                            kalem_val = ct
                        elif any(k in cnu for k in ("FDNAM", "FNAME", "TBNA")) and not teknik_val:
                            teknik_val = ct
                        elif any(k in cnu for k in ("FEHGR", "STATXT", "TEXT", "BEZEI", "SCRTX")) or len(ct) > len(tanim_val):
                            tanim_val = ct
                    joined = " | ".join(ct for _, ct in vals)
                    if joined.strip("0 ") == "":
                        continue
                    rows.append({
                        "satir": r,
                        "kalem": kalem_val or "Başlık",
                        "alanTanimi": tanim_val or joined,
                        "teknikAlan": teknik_val,
                        "detay": joined,
                    })
                return rows, c, "table"
        except Exception:
            continue

    # 2) GuiGridView (ALV Eksiklik Günlüğü)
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
                    tanim_val = ""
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
                            kalem_val = v
                        elif "FDNAM" in cu or "FNAME" in cu:
                            teknik_val = v
                        elif len(v) > len(tanim_val) and not v.isdigit():
                            tanim_val = v
                    if vals:
                        rows.append({
                            "satir": r,
                            "kalem": kalem_val or "Başlık",
                            "alanTanimi": tanim_val or " | ".join(vals),
                            "teknikAlan": teknik_val,
                            "detay": " | ".join(vals),
                        })
                return rows, c, "grid"
        except Exception:
            continue

    return rows, None, ""


def _return_to_va01_overview(session) -> None:
    """Eksiklik günlüğü veya alt ekranlardan KAYDETMEDEN (yalnızca F3 / Geri ile) VA01 ana ekranına döner."""
    for _ in range(6):
        try:
            tbl, _, _ = find_item_table(session)
            if tbl is not None:
                return
            prog = str(getattr(session.Info, "Program", "") or "").upper()
            scr = str(getattr(session.Info, "ScreenNumber", "") or "")
            if prog == "SAPMV45A" and scr in ("4001", "0101"):
                return
            # Önce açık popup varsa kapat
            dismiss_popups_and_atp(session, max_steps=4, adim="Genel Bakışa Dönüş")
            # F3 (Back = VKey 3) — ASLA VKey 11 (Save) kullanılmaz!
            session.findById("wnd[0]").sendVKey(3)
            time.sleep(0.35)
            # 'Belgeden çıkılsın mı?' onay penceresi çıkarsa 'Hayır / İptal' diyerek sipariş verisini koru!
            try:
                w1 = session.findById("wnd[1]")
                w1_txt = " ".join(
                    str(getattr(c, "Text", "") or "") for c in _collect_controls(w1, max_depth=4)
                ).lower()
                if any(k in w1_txt for k in ("kaydedilsin", "save", "çıkılsın", "iptal")):
                    TELEMETRY.record_popup(w1, "wnd[1]", "İptal (Veriyi Koru)", "Genel Bakışa Dönüş")
                    for cancel_id in ("wnd[1]/usr/btnSPOP-OPTION2", "wnd[1]/tbar[0]/btn[12]"):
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
    """
    Alt ekranlardan (ATP / Başlık Detay / Kalem Çizelge Satırı vb.) KAYDETMEDEN VA01 Genel Bakış
    kalem tablosuna (tblSAPMV45ATCTRL_U_ERF_AUFTRAG) geri döner ve (tbl, tbl_id, col_map) verir.
    """
    tbl, tbl_id, col_map = find_item_table(session)
    if tbl is not None:
        return tbl, tbl_id, col_map

    dismiss_popups_and_atp(session, max_steps=10, adim="Kalem Tablosuna Dönüş")
    tbl, tbl_id, col_map = find_item_table(session)
    if tbl is not None:
        return tbl, tbl_id, col_map

    # Genel Bakış ekranında farklı bir sekmedeysek Satış (tabpT\01) veya Kaleme Genel Bakış (tabpT\02) sekmesini seç
    for tab_id in (
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02",
    ):
        try:
            session.findById(tab_id).select()
            time.sleep(0.25)
            tbl, tbl_id, col_map = find_item_table(session)
            if tbl is not None:
                return tbl, tbl_id, col_map
        except Exception:
            continue

    _return_to_va01_overview(session)
    for tab_id in (
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02",
    ):
        try:
            session.findById(tab_id).select()
            time.sleep(0.25)
            break
        except Exception:
            continue

    return find_item_table(session)


def _is_header_incompletion_row(r_item: dict) -> bool:
    kalem_txt = _norm_compare(str(r_item.get("kalem") or ""))
    digits = re.sub(r"\D+", "", str(r_item.get("kalem") or "")).lstrip("0")
    return digits == "" or "BASLIK" in kalem_txt or "HEADER" in kalem_txt


def inspect_and_resolve_incompletion_log(
    session,
    talep: dict,
    kalemler: list[dict],
    doldurulan: list[str],
    uyarilar: list[str],
    scope: str = "all",
) -> None:
    """
    VA01'de Düzenle -> Eksiklik günlüğü (=AUFB) komutunu çalıştırır (KAYDETMEDEN!).
    scope='header' -> Kalemlere geçmeden ÖNCE yalnızca Başlık (000000) eksiklerini tamamlar.
    scope='all'    -> Kalemler girildikten SONRA tüm kalan eksikleri tamamlar.
    """
    etiket = "Başlık Eksiklik Günlüğü" if scope == "header" else "Eksiklik Günlüğü"
    try:
        session.findById("wnd[0]/tbar[0]/okcd").text = "=AUFB"
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.5)
        dismiss_popups_and_atp(session, max_steps=6, adim=f"{etiket} (=AUFB)")

        sbar_txt = status_text(session)
        sbar_norm = _norm_compare(sbar_txt)
        if any(k in sbar_norm for k in ("BELGE TAMAM", "EKSIKLIK YOK", "DOCUMENT IS COMPLETE", "NO INCOMPLET")):
            doldurulan.append(f"{etiket}=Tamam (Eksik Yok)")
            return

        ilk_rows, ctrl, kind = _read_incompletion_rows(session)
        if scope == "all" or not TELEMETRY.eksiklik_ilk:
            TELEMETRY.eksiklik_ilk = ilk_rows
        if not ilk_rows:
            _return_to_va01_overview(session)
            return

        denenen_imzalar: set[str] = set()

        for _ in range(min(len(ilk_rows) + 2, 12)):
            cur_rows, cur_ctrl, cur_kind = _read_incompletion_rows(session)
            if not cur_rows or cur_ctrl is None:
                break

            hedef = None
            for r_item in cur_rows:
                if scope == "header" and not _is_header_incompletion_row(r_item):
                    continue
                sig = f"{r_item.get('kalem')}|{r_item.get('alanTanimi')}"
                if sig not in denenen_imzalar:
                    denenen_imzalar.add(sig)
                    hedef = r_item
                    break
            if hedef is None:
                break

            row_idx = int(hedef.get("satir", 0))
            jumped = False
            try:
                if cur_kind == "table":
                    try:
                        cur_ctrl.GetAbsoluteRow(row_idx).Selected = True
                    except Exception:
                        pass
                    try:
                        cur_ctrl.GetCell(row_idx, 0).setFocus()
                    except Exception:
                        pass
                    for complete_btn in ("wnd[0]/tbar[1]/btn[2]", "wnd[0]/tbar[1]/btn[5]"):
                        try:
                            session.findById(complete_btn).press()
                            jumped = True
                            break
                        except Exception:
                            continue
                    if not jumped:
                        session.findById("wnd[0]").sendVKey(2)
                        jumped = True
                elif cur_kind == "grid":
                    cur_ctrl.currentCellRow = row_idx
                    cur_ctrl.selectedRows = str(row_idx)
                    try:
                        cur_ctrl.doubleClickCurrentCell()
                    except Exception:
                        session.findById("wnd[0]").sendVKey(2)
                    jumped = True
                time.sleep(0.45)
            except Exception:
                jumped = False

            filled_ok = False
            if jumped:
                try:
                    gf = getattr(session.ActiveWindow, "GuiFocus", None)
                    f_name = str(getattr(gf, "Name", "") or "") if gf is not None else str(hedef.get("teknikAlan") or "")
                    val = _resolve_value_for_sap_field(
                        f_name,
                        str(hedef.get("alanTanimi") or ""),
                        str(hedef.get("kalem") or ""),
                        talep,
                        kalemler,
                    )
                    if gf is not None and val and getattr(gf, "Changeable", True):
                        ctype = str(getattr(gf, "Type", "") or "")
                        if ctype == "GuiComboBox":
                            try:
                                gf.key = val
                            except Exception:
                                set_if_exists(session, [str(getattr(gf, "Id", ""))], val)
                        else:
                            max_l = int(getattr(gf, "MaxLength", 0) or 0)
                            gf.text = val[:max_l] if max_l > 0 else val
                        try:
                            session.findById("wnd[0]/tbar[1]/btn[4]").press()
                        except Exception:
                            session.findById("wnd[0]").sendVKey(0)
                        time.sleep(0.45)
                        dismiss_popups_and_atp(session, max_steps=10, adim=f"{etiket} Tamamlama ({f_name})")
                        if status_type(session) != "E":
                            filled_ok = True
                            TELEMETRY.eksiklik_giderilen.append({
                                "kalem": hedef.get("kalem"),
                                "alan": hedef.get("alanTanimi"),
                                "alanTanimi": hedef.get("alanTanimi"),
                                "teknikAlan": f_name,
                                "girilenDeger": val,
                                "yazilanDeger": val,
                            })
                            doldurulan.append(f"Eksiklik Giderildi ({f_name}={val})")
                    if not filled_ok:
                        session.findById("wnd[0]").sendVKey(3)
                        time.sleep(0.35)
                except Exception:
                    try:
                        session.findById("wnd[0]").sendVKey(3)
                        time.sleep(0.3)
                    except Exception:
                        pass

        son_rows, _, _ = _read_incompletion_rows(session)
        if scope == "all":
            if son_rows:
                TELEMETRY.eksiklik_kalan = [
                    {k: v for k, v in r.items() if k != "_sig"} for r in son_rows
                ]
                ozet_str = ", ".join(f"{r.get('kalem')}: {r.get('alanTanimi')}" for r in TELEMETRY.eksiklik_kalan[:6])
                uyarilar.append(f"SAP Eksiklik Günlüğünde {len(TELEMETRY.eksiklik_kalan)} alan kaldı: {ozet_str}")
            else:
                TELEMETRY.eksiklik_kalan = []
                if TELEMETRY.eksiklik_giderilen:
                    doldurulan.append(f"Eksiklik Günlüğü={len(TELEMETRY.eksiklik_giderilen)} alan otomatik tamamlandı")

        _return_to_va01_overview(session)
    except Exception as ex:
        log(f"WARN: {etiket} kontrolünde uyarı: {ex}")
        _return_to_va01_overview(session)


def complete_header_detail_tabs(session, talep: dict, doldurulan: list[str]) -> None:
    """
    Kalem girişine geçmeden ÖNCE, Genel Bakış ekranında yer almayan Başlık Detay (=KAUF) alanlarını
    (Sipariş Nedeni, Satış Bürosu/Grubu, Ödeme Koşulu, Incoterms, Sözleşme Tarihleri, CRM Teklif / Atama No)
    başlık sekmelerinde tamamlar ve Genel Bakış'a döner.
    """
    siparis_nedeni = str(talep.get("siparisNedeni") or "").strip()
    odeme_kosulu = str(talep.get("odemeKosulu") or "").strip()
    inco1 = str(talep.get("inco1") or "").strip()
    inco2 = str(talep.get("inco2") or "").strip()
    soz_bas = str(talep.get("sozlesmeBaslangic") or "").strip()
    soz_bit = str(talep.get("sozlesmeBitis") or "").strip()
    crm_no = str(talep.get("crmTeklifNo") or "").strip()
    proje_hesap = str(talep.get("projeHesapNo") or "").strip()

    # Yalnızca Genel Bakış'ta henüz doldurulmamış başlık verisi varsa =KAUF ekranına gir
    eksik_baslik_var = (
        (siparis_nedeni and not any(x.startswith("Sip.Nedeni=") for x in doldurulan))
        or (odeme_kosulu and not any(x.startswith("Ödeme Koşulu=") for x in doldurulan))
        or ((inco1 or inco2) and not any(x.startswith("Incoterms=") for x in doldurulan))
        or (soz_bas and not any(x.startswith("Söz.Bşl=") for x in doldurulan))
        or bool(crm_no)
        or bool(proje_hesap)
    )
    if not eksik_baslik_var:
        return

    try:
        session.findById("wnd[0]/tbar[0]/okcd").text = "=KAUF"
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.45)
        dismiss_popups_and_atp(session, max_steps=5, adim="Başlık Detay (=KAUF)")

        # Sekme 1: Başlık -> Satış (tabpT\01) — Sipariş Nedeni, Belge PB, Satış Bürosu/Grubu
        if siparis_nedeni:
            if set_if_exists(session, [
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4301/cmbVBAK-AUGRU",
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4301/ctxtVBAK-AUGRU",
            ], siparis_nedeni):
                doldurulan.append(f"Sip.Nedeni={siparis_nedeni}")

        # Sekme 4 / Faturalama veya Ticari (tabpT\03 / tabpT\04) — Ödeme Koşulu & Incoterms
        if (odeme_kosulu and not any(x.startswith("Ödeme Koşulu=") for x in doldurulan)) or (
            (inco1 or inco2) and not any(x.startswith("Incoterms=") for x in doldurulan)
        ):
            for bill_tab in (
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\03",
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\04",
            ):
                try:
                    session.findById(bill_tab).select()
                    time.sleep(0.25)
                    if odeme_kosulu and set_if_exists(session, [
                        f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4303/ctxtVBKD-ZTERM",
                        f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4352/ctxtVBKD-ZTERM",
                    ], odeme_kosulu):
                        doldurulan.append(f"Ödeme Koşulu={odeme_kosulu}")
                    if inco1:
                        set_if_exists(session, [
                            f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4303/ctxtVBKD-INCO1",
                            f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4352/ctxtVBKD-INCO1",
                        ], inco1)
                    if inco2 and set_if_exists(session, [
                        f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4303/txtVBKD-INCO2",
                        f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4352/txtVBKD-INCO2",
                        f"{bill_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4303/txtVBKD-INCO2_L",
                    ], inco2):
                        doldurulan.append(f"Incoterms={inco1} {inco2}".strip())
                except Exception:
                    continue

        # Sekme Muhasebe (tabpT\06) — Atama Numarası (VBAK-ZUONR -> CRM Teklif No / Proje Hesap No)
        atama_val = crm_no or proje_hesap
        if atama_val:
            for acc_tab in (
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\06",
                "wnd[0]/usr/tabsTAXI_TABSTRIP_HEAD/tabpT\\05",
            ):
                try:
                    session.findById(acc_tab).select()
                    time.sleep(0.25)
                    if set_if_exists(session, [
                        f"{acc_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4305/txtVBAK-ZUONR",
                        f"{acc_tab}/ssubSUBSCREEN_BODY:SAPMV45A:4305/ctxtVBAK-ZUONR",
                    ], atama_val):
                        doldurulan.append(f"Atama(CRM)={atama_val}")
                        break
                except Exception:
                    continue

        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.3)
        dismiss_popups_and_atp(session, max_steps=6, adim="Başlık Detay Doğrulama")
        _return_to_va01_overview(session)
    except Exception as ex:
        log(f"WARN: Başlık detay sekmesi kontrolünde uyarı: {ex}")
        _return_to_va01_overview(session)


def _read_table_cell_text(session, col_map: dict[str, str], field_names: list[str], row_in_page: int) -> str:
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


def _find_next_empty_item_row(session, start_scroll_hint: int = 0) -> tuple[object | None, dict[str, str], int, int]:
    """
    Kalem tablosunda (BOM patlamasıyla eklenen alt satırları ezmemek için) gerçekten boş olan
    ilk satırı bulur ve (tbl, col_map, row_in_page, abs_row) döner.
    """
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
            mat_txt = _read_table_cell_text(session, col_map, ["RV45A-MABNR"], r)
            if mat_txt == "":
                return tbl, col_map, r, cur_pos + r

        cur_pos += max(1, vis_rows - 2)

    return tbl, col_map, 0, cur_pos


def _locate_entered_item_row(session, malz_target: str, abs_row_hint: int) -> tuple[object | None, dict[str, str], int]:
    """
    Enter + ATP sonrası aynı kalemin satırını (BOM patlaması olsa dahi) bulup (tbl, col_map, row_in_page) döner.
    """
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

    target_norm = _norm_compare(malz_target).lstrip("0")
    expected_in_page = max(0, min(vis_rows - 1, abs_row_hint - int(getattr(tbl.verticalScrollbar, "position", 0))))

    # Önce beklenen satırı kontrol et
    cur_mat = _norm_compare(_read_table_cell_text(session, col_map, ["RV45A-MABNR"], expected_in_page)).lstrip("0")
    if cur_mat and (cur_mat == target_norm or target_norm in cur_mat or cur_mat in target_norm):
        return tbl, col_map, expected_in_page

    # Yoksa görünür satırları tara (en son eşleşeni seç)
    matched_r = -1
    for r in range(vis_rows):
        m_txt = _norm_compare(_read_table_cell_text(session, col_map, ["RV45A-MABNR"], r)).lstrip("0")
        if m_txt and (m_txt == target_norm or target_norm in m_txt or m_txt in target_norm):
            matched_r = r
    if matched_r >= 0:
        return tbl, col_map, matched_r

    return tbl, col_map, expected_in_page


def _make_result(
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
            "kontrolEdildi": True,
            "belgeTam": len(TELEMETRY.eksiklik_kalan) == 0,
            "ilkTespit": [{k: v for k, v in r.items() if k != "_sig"} for r in TELEMETRY.eksiklik_ilk],
            "otomatikGiderilen": TELEMETRY.eksiklik_giderilen,
            "kalanEksikler": TELEMETRY.eksiklik_kalan,
        },
        "ekranSnapshot": capture_screen_snapshot(session) if session is not None else {},
        "pythonHatasi": python_hatasi,
    }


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
    # BÖLÜM 1 (ÖNCELİKLİ): ÖNCE TÜM BAŞLIK VERİLERİ EKSİKSİZ TAMAMLANIR!
    # =========================================================================

    # ── AŞAMA 1.1: /nVA01 İlk Ekran (Sipariş Türü & Organizasyon Verileri) ──
    session.findById("wnd[0]/tbar[0]/okcd").text = "/nVA01"
    session.findById("wnd[0]").sendVKey(0)
    time.sleep(0.5)
    TELEMETRY.record_sbar(session, "VA01 Açılışı")

    siparis_turu = talep.get("siparisTuru") or "ZSTD"
    satis_org = talep.get("satisOrganizasyonu") or "9990"
    if satis_org == "9990" and talep.get("satisOrgOverride"):
        satis_org = talep.get("satisOrgOverride")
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
        uyarilar.append(f"VA01 Organizasyon Ekranı Hatası: {err_org}")
        return _make_result(
            session,
            ok=False,
            hata_kodu="sap_org_error",
            mesaj=f"VA01 başlangıç/organizasyon ekranında SAP hatası oluştu: {err_org}",
            doldurulan=doldurulan,
            uyarilar=uyarilar,
        )

    # ── AŞAMA 1.2: Başlık Muhatapları (Sipariş Veren & Malı Teslim Alan) ──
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
            uyarilar.append(f"'{sv_name}' için F4 'Ad' aramasında müşteri kodu bulunamadı; lütfen SAP ekranından seçin.")
    elif sv_code:
        if set_if_exists(session, kuagv_ids, sv_code):
            doldurulan.append(f"Sipariş Veren={sv_code}")

    kuwev_obj = find_first(session, kuwev_ids)

    if not ta_code:
        if not ta_name or _norm_compare(ta_name) == _norm_compare(sv_name):
            ta_code = sv_code
        elif kuwev_obj is not None:
            ta_code = resolve_customer_via_f4(session, kuwev_obj.Id, ta_name)
            if ta_code:
                doldurulan.append(f"Malı Teslim Alan (F4)={ta_code}")
            else:
                uyarilar.append(f"'{ta_name}' için F4 'Ad' aramasında Malı Teslim Alan kodu bulunamadı.")

    if ta_code:
        if set_if_exists(session, kuwev_ids, ta_code) and f"Malı Teslim Alan (F4)={ta_code}" not in doldurulan:
            doldurulan.append(f"Malı Teslim Alan={ta_code}")

    if not sv_code:
        uyarilar.append("Sipariş Veren müşteri kodu boş olduğu için SAP kalem doğrulamasını bekletebilir!")

    # Önce muhatapları Enter ile SAP'ye doğrulat ki müşteri ana verileri başlığa çekilsin
    if sv_code:
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.55)
        dismiss_popups_and_atp(session, max_steps=10, adim="Başlık Muhatap Doğrulama")
        if status_type(session) == "E":
            err_msg = status_text(session)
            uyarilar.append(f"SAP Muhatap Hatası: {err_msg}")
            return _make_result(
                session,
                ok=False,
                hata_kodu="sap_header_error",
                mesaj=f"VA01 başlık muhatap doğrulamasında SAP hatası oluştu: {err_msg}",
                doldurulan=doldurulan,
                uyarilar=uyarilar,
            )

    # ── AŞAMA 1.3: Genel Bakış Tüm Başlık Alanları (SAS, Tarihler, PB, Sözleşme, Ödeme, Incoterms, Sipariş Nedeni) ──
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

    if set_if_exists(session, [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/txtVBKD-BSTKD",
        "wnd[0]/usr/txtVBKD-BSTKD",
    ], sas_no):
        doldurulan.append(f"SAS No={sas_no}")

    if set_if_exists(session, [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBKD-BSTDK",
        "wnd[0]/usr/ctxtVBKD-BSTDK",
    ], sas_tarihi):
        doldurulan.append(f"SAS Trh={sas_tarihi}")

    set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-PRGBZ",
    ], "D")
    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\02/ssubSUBSCREEN_BODY:SAPMV45A:4401/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT",
    ], istenen_teslim):
        doldurulan.append(f"İstenen Tsl.Trh={istenen_teslim}")

    if set_if_exists(session, [
        "wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBAK-WAERK",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBAK-WAERK",
    ], para_birimi):
        doldurulan.append(f"Belge PB={para_birimi}")

    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEBG",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVEDA-VBEGDAT",
    ], soz_bas):
        doldurulan.append(f"Söz.Bşl={soz_bas}")

    if set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEEN",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVEDA-VENDDAT",
    ], soz_bit):
        doldurulan.append(f"Söz.Bitiş={soz_bit}")

    if odeme_kosulu and set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-ZTERM",
    ], odeme_kosulu):
        doldurulan.append(f"Ödeme Koşulu={odeme_kosulu}")

    if inco1:
        set_if_exists(session, [
            "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-INCO1",
        ], inco1)
    if inco2:
        if set_if_exists(session, [
            "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/txtVBKD-INCO2",
            "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/txtVBKD-INCO2_L",
        ], inco2):
            doldurulan.append(f"Incoterms={inco1} {inco2}".strip())

    if siparis_nedeni and set_if_exists(session, [
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/cmbVBAK-AUGRU",
        "wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBAK-AUGRU",
    ], siparis_nedeni):
        doldurulan.append(f"Sip.Nedeni={siparis_nedeni}")

    if sv_code:
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(0.5)
        dismiss_popups_and_atp(session, max_steps=10, adim="Başlık Verileri Doğrulama")
        if status_type(session) == "E":
            err_hdr = status_text(session)
            uyarilar.append(f"SAP Başlık Verileri Hatası: {err_hdr}")
            return _make_result(
                session,
                ok=False,
                hata_kodu="sap_header_error",
                mesaj=f"VA01 başlık verileri doğrulamasında SAP hatası oluştu: {err_hdr}",
                doldurulan=doldurulan,
                uyarilar=uyarilar,
            )

    # ── AŞAMA 1.4: Başlık Detay Sekmeleri (=KAUF) & Kalem Öncesi BAŞLIK Eksiklik Günlüğü (=AUFB) ──
    if sv_code:
        complete_header_detail_tabs(session, talep, doldurulan)
        if check_incompletion:
            inspect_and_resolve_incompletion_log(session, talep, kalemler, doldurulan, uyarilar, scope="header")

    # =========================================================================
    # BÖLÜM 2 (EN SON): BAŞLIK BİTTİKTEN SONRA KALEM VERİLERİ TEK TEK GİRİLİR!
    # =========================================================================
    tbl, tbl_id, col_map = ensure_va01_item_table(session)
    if tbl is None:
        uyarilar.append("VA01 kalem tablosuna ulaşılamadı (SAP zorunlu başlık/muhatap alanı bekliyor olabilir).")
        return _make_result(
            session,
            ok=False,
            hata_kodu="item_table_unreachable",
            mesaj="VA01 kalem tablosuna ulaşılamadı; başlık ekranında zorunlu bir alan veya hata bekliyor.",
            doldurulan=doldurulan,
            uyarilar=uyarilar,
        )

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

        tbl, col_map, row_in_page, abs_row = _find_next_empty_item_row(session, next_scroll_hint)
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

        # 1. Adım: Malzeme, Miktar, Birim, Teslim Tarihi, Üst Kalem, Üretim Yeri
        ok_m = set_table_cell(session, col_map, ["RV45A-MABNR"], row_in_page, malz)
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

        if not ok_m:
            continue

        kalem_yazilan += 1

        if sv_code:
            # Kalemi doğrula ve Kullanılabilirlik Kontrolü (ATP / SAPLATPC) ekranını hemen çöz!
            session.findById("wnd[0]").sendVKey(0)
            time.sleep(0.55)
            dismiss_popups_and_atp(session, max_steps=25, adim=f"Kalem #{idx + 1} ({malz}) & ATP")

            if status_type(session) == "E":
                err_item = status_text(session)
                uyarilar.append(f"SAP Kalem #{idx + 1} ({malz}) Hatası: {err_item}")
                return _make_result(
                    session,
                    ok=False,
                    hata_kodu="sap_item_error",
                    mesaj=f"VA01 Kalem #{idx + 1} ({malz}) doğrulamasında SAP hatası oluştu: {err_item}",
                    doldurulan=doldurulan,
                    uyarilar=uyarilar,
                )

            # 2. Adım: Aynı kalem satırını tekrar bulup Birim Fiyat, PB ve PYP Öğesini yaz
            fiyat = format_sap_dec(str(k.get("birimFiyat") or ""))
            pb = str(k.get("paraBirimi") or "").strip()
            pyp = str(k.get("pypOgesi") or "").strip()
            ic_sip = str(k.get("icSiparis") or "").strip()

            if any([fiyat, pb, pyp, ic_sip]):
                tbl2, col_map2, r2 = _locate_entered_item_row(session, malz, abs_row)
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

    # Tabloyu en üste sar
    try:
        tbl_end, _, _ = ensure_va01_item_table(session)
        if tbl_end is not None and int(getattr(tbl_end.verticalScrollbar, "position", 0)) > 0:
            tbl_end.verticalScrollbar.position = 0
    except Exception:
        pass

    # ── BÖLÜM 3: Son (Kalem + Genel) SAP Eksiklik Günlüğü (=AUFB) Kontrolü (KAYDETMEDEN!) ──
    if sv_code and check_incompletion:
        inspect_and_resolve_incompletion_log(session, talep, kalemler, doldurulan, uyarilar, scope="all")

    kalan_eksik_sayisi = len(TELEMETRY.eksiklik_kalan)
    son_sbar_tip = status_type(session)
    if son_sbar_tip == "E":
        err_end = status_text(session)
        return _make_result(
            session,
            ok=False,
            hata_kodu="sap_error",
            mesaj=f"SAP durum çubuğunda hata mesajı kaldı: {err_end}",
            doldurulan=doldurulan,
            uyarilar=uyarilar,
        )

    ozet_mesaj = (
        f"VA01 (Önce Başlık -> En Son Kalemler + ATP Kontrolü) dolduruldu (KAYDEDİLMEDİ) — SAP Eksiklik Günlüğünde {kalan_eksik_sayisi} eksik alan kaldı."
        if kalan_eksik_sayisi > 0
        else "VA01 önce tüm başlık verileri, en son kalemler, Kullanılabilirlik Kontrolü (ATP) ve Eksiklik Günlüğü ile eksiksiz dolduruldu (KAYDEDİLMEDİ)."
    )

    # DİKKAT: HİÇBİR KOŞULDA KAYDETME (Ctrl+S / Save YOK)!
    return _make_result(
        session,
        ok=True,
        hata_kodu="incompletion_remaining" if kalan_eksik_sayisi > 0 else None,
        mesaj=ozet_mesaj,
        doldurulan=doldurulan,
        uyarilar=uyarilar,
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
        err_res = _make_result(
            session,
            ok=False,
            hata_kodu="python_exception",
            mesaj=f"VA01 Python otomasyon hatası: {e}",
            doldurulan=[],
            uyarilar=[str(e)],
            python_hatasi=tb,
        )
        log("RESULT_JSON:" + json.dumps(err_res, ensure_ascii=False))
        sys.exit(0)


if __name__ == "__main__":
    main()
