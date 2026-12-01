import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { api } from './api.js';
import RichAiMarkdown, { markdownToSafeHtml } from './RichAiMarkdown.jsx';

const fmtNum = (v, d = 2) =>
  v == null || v === '' || isNaN(v) ? '-' : new Intl.NumberFormat('tr-TR', { maximumFractionDigits: d }).format(v);
const fmtDate = (v) => {
  if (!v) return '-';
  const d = new Date(v);
  return isNaN(d) ? v : d.toLocaleDateString('tr-TR');
};

const KONTROL_ETIKET = {
  ENGEL: { cls: 'red', text: '🔴 Engel Var' },
  UYARI: { cls: 'orange', text: '🟠 Uyarı (Onay Bekliyor)' },
  ONAYLI: { cls: 'blue', text: '✓ Onaylandı (VA01 Hazır)' },
  HAZIR: { cls: 'green', text: '🟢 Doğrudan Hazır' },
};

const TALEP_ALANLARI = [
  ['surec_no', 'Süreç No'], ['belge_no', 'Belge No'], ['belge_tarihi', 'Belge Tarihi', 'date'],
  ['sd_belge_no', 'Mevcut SD Belge No'], ['siparis_turu', 'Sipariş Türü'], ['crm_teklif_no', 'CRM Teklif No'],
  ['aselsan_sozlesme_no', 'ASELSAN Sözleşme No'], ['sozlesme_adi', 'Sözleşme Adı'],
  ['orijinal_sozlesme_tutari_ham', 'Orijinal Sözleşme Tutarı'], ['sozlesme_imza_tarihi', 'Sözleşme İmza', 'date'],
  ['sozlesme_baslangic_tarihi', 'Sözleşme Başlangıç', 'date'], ['sozlesme_bitis_tarihi', 'Sözleşme Bitiş', 'date'],
  ['sozlesme_teslim_tarihi', 'Sözleşme Teslim', 'date'], ['sas_no', 'SAS No'], ['sas_tarihi', 'SAS Tarihi', 'date'],
  ['satis_organizasyonu', 'Satış Org.'], ['dagitim_kanali', 'Dağıtım Kanalı'], ['satis_kategorisi', 'Satış Kategorisi'],
  ['satis_burosu', 'Satış Bürosu'], ['satis_grubu', 'Satış Grubu'], ['uretim_yeri', 'Üretim Yeri'],
  ['odeme_sekli', 'Ödeme Şekli'], ['fatura_tipi', 'Fatura Tipi'], ['incoterms', 'Incoterms'],
  ['siparis_veren', 'Sipariş Veren'], ['mali_teslim_alan', 'Malı Teslim Alan'], ['fatura_alicisi', 'Fatura Alıcısı'],
  ['odeyen', 'Ödeyen'], ['son_kullanici', 'Son Kullanıcı'], ['satis_sorumlusu', 'Satış Sorumlusu'],
  ['mip_sorumlusu', 'MIP Sorumlusu'], ['proje_hesap_no', 'Proje Hesap No'], ['eskalasyona_tabi', 'Eskalasyona Tabi'],
  ['talep_eden_ad_soyad', 'Talep Eden'], ['talep_eden_departman', 'Departman'], ['akis_durumu', 'Akış Durumu'],
];

const BOS_VA01 = {
  siparisVeren: '',
  maliTeslimAlan: '',
  sonKullanici: '',
  sasNo: '',
  sasTarihi: '',
  istenenTeslimTarihi: '',
  aselsanSozlesmeNo: 'SS',
  crmTeklifNo: '',
  faturaTipi: 'M',
  orijinalSozlesmeTutari: '',
  sozlesmeImzaTarihi: '',
  sozlesmeBaslangic: '',
  sozlesmeBitis: '',
  odemeKosulu: '',
  inco1: '',
  inco2: '',
  paraBirimi: '',
  satisOrg: '',
  dagitimKanali: '',
  bolum: '10',
  uretimYeri: '',
  siparisNedeni: '',
  zorlaKalemTipi: false,
};

const ASELIXAI_MODELLER = [
  'Qwen3-Next-80B-A3B-Instruct',
  'Qwen3.6-Flash-Next-FP8',
  'DeepSeek-V4.1-Flash-1017',
  'openai/gpt-oss-120b',
  'gemma-4-31B-it',
  'Qwen3-VL-8B-Instruct',
];

function LlmSuiteMcpModal({ onClose, onSaved }) {
  const [durum, setDurum] = useState(null);
  const [form, setForm] = useState({
    baseUrl: 'https://llmsuiteflow.aiplatform.aselsan.com.tr',
    flowId: '',
    apiKey: '',
    timeoutSec: 300,
    chatInputId: '',
    sslDogrula: true,
    va01FlowBaseUrl: 'https://llmsuiteflow.aiplatform.aselsan.com.tr',
    va01FlowId: '',
    va01FlowApiKey: '',
    va01FlowTimeoutSec: 300,
    va01FlowChatInputId: '',
    va01OtoDuzeltAktif: true,
    va01OtoDuzeltMaxDeneme: 2,
    mcpPort: 5101,
    va01McpPort: 5102,
    aiApiUrl: 'https://api.aselixai.aselsan.com.tr/v1',
    aiApiKey: '',
    aiModel: 'Qwen3-Next-80B-A3B-Instruct',
    mcpPublicUrl: '',
    va01McpPublicUrl: '',
  });
  const [modeller, setModeller] = useState(ASELIXAI_MODELLER);
  const [testSonuc, setTestSonuc] = useState(null);
  const [va01TestSonuc, setVa01TestSonuc] = useState(null);
  const [mcpOnizleme, setMcpOnizleme] = useState('');
  const [va01McpOnizleme, setVa01McpOnizleme] = useState('');
  const [ornekSurec, setOrnekSurec] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.llmSuiteDurum()
      .then((d) => {
        setDurum(d);
        const bazMcp = d.portlar?.mcpPort || d.mcp?.port || 5101;
        setForm({
          baseUrl: d.llmSuite?.baseUrl || 'https://llmsuiteflow.aiplatform.aselsan.com.tr',
          flowId: d.llmSuite?.flowId || '',
          apiKey: d.llmSuite?.apiKeyMaskeli || '',
          timeoutSec: d.llmSuite?.timeoutSec || 300,
          chatInputId: d.llmSuite?.chatInputId || '',
          sslDogrula: d.llmSuite?.sslDogrula ?? true,
          va01FlowBaseUrl: d.va01Flow?.baseUrl || d.llmSuite?.baseUrl || 'https://llmsuiteflow.aiplatform.aselsan.com.tr',
          va01FlowId: d.va01Flow?.flowId || '',
          va01FlowApiKey: d.va01Flow?.apiKeyMaskeli || '',
          va01FlowTimeoutSec: d.va01Flow?.timeoutSec || 300,
          va01FlowChatInputId: d.va01Flow?.chatInputId || '',
          va01OtoDuzeltAktif: d.va01Flow?.otoDuzeltAktif ?? true,
          va01OtoDuzeltMaxDeneme: d.va01Flow?.otoDuzeltMaxDeneme || 2,
          mcpPort: bazMcp,
          va01McpPort: d.portlar?.va01McpPort || d.va01Mcp?.port || bazMcp + 1,
          aiApiUrl: d.direktAi?.apiUrl || 'https://api.aselixai.aselsan.com.tr/v1',
          aiApiKey: d.direktAi?.apiKeyMaskeli || '',
          aiModel: d.direktAi?.model || 'Qwen3-Next-80B-A3B-Instruct',
          mcpPublicUrl: '',
          va01McpPublicUrl: '',
        });
      })
      .catch((e) => toast.error(e.message));
  }, []);

  const setF = (k, v) => setForm((p) => ({ ...p, [k]: v }));

  const hazirlaPayload = () => ({
    ...form,
    timeoutSec: Number(form.timeoutSec) || 300,
    va01FlowTimeoutSec: Number(form.va01FlowTimeoutSec) || 300,
    va01OtoDuzeltMaxDeneme: Number(form.va01OtoDuzeltMaxDeneme) || 2,
    mcpPort: Number(form.mcpPort) || 5101,
    va01McpPort: Number(form.va01McpPort) || (Number(form.mcpPort) || 5101) + 1,
  });

  const kaydet = async () => {
    setBusy(true);
    try {
      const r = await api.llmSuiteAyarlarKaydet(hazirlaPayload());
      toast.success(r.mesaj || 'Ayarlar kaydedildi.');
      const guncel = await api.llmSuiteDurum();
      setDurum(guncel);
      onSaved?.();
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const baglantiTest = async () => {
    setBusy(true);
    setTestSonuc(null);
    try {
      await api.llmSuiteAyarlarKaydet(hazirlaPayload());
      const r = await api.llmSuiteTest();
      setTestSonuc({ ok: true, metin: r.yanit || 'Bağlantı başarılı!', sureMs: r.sureMs });
      toast.success('1. LLM Suite Flow (SD Analiz) bağlantısı başarılı!');
      onSaved?.();
    } catch (e) {
      setTestSonuc({ ok: false, metin: e.message });
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const va01FlowBaglantiTest = async () => {
    setBusy(true);
    setVa01TestSonuc(null);
    try {
      await api.llmSuiteAyarlarKaydet(hazirlaPayload());
      const r = await api.va01FlowTest();
      setVa01TestSonuc({
        ok: true,
        metin: r.cikarilanKod || r.yanit || 'Bağlantı başarılı!',
        sureMs: r.sureMs,
        model: r.model,
      });
      toast.success('2. VA01 Kod Düzeltme Flow bağlantısı başarılı!');
      onSaved?.();
    } catch (e) {
      setVa01TestSonuc({ ok: false, metin: e.message });
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const canliModelleriGetir = async () => {
    setBusy(true);
    try {
      const r = await api.llmModeller(form.aiApiUrl, form.aiApiKey);
      if (r.modeller?.length) {
        setModeller(r.modeller);
        toast.success(`${r.modeller.length} aktif model /models uç noktasından yüklendi.`);
      }
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const mcpDene = async (aracAdi) => {
    setBusy(true);
    try {
      const args = aracAdi === 'sd_talep_listesi'
        ? { limit: 10 }
        : { surec_no: Number(ornekSurec) || 0 };
      const r = await api.mcpAracDene(aracAdi, args);
      setMcpOnizleme(r.metin || '');
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const va01McpDene = async (aracAdi) => {
    setBusy(true);
    try {
      const args = aracAdi === 'va01_talep_payload_getir' || aracAdi === 'va01_son_calisma_logu'
        ? (ornekSurec ? { surec_no: Number(ornekSurec) } : {})
        : {};
      const r = await api.va01McpAracDene(aracAdi, args);
      setVa01McpOnizleme(r.metin || '');
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const kopyala = (txt, baslik = 'Kopyalandı') => {
    navigator.clipboard.writeText(txt || '');
    toast.success(baslik);
  };

  const mcp = durum?.mcp;
  const va01Mcp = durum?.va01Mcp;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="panel-head" style={{ borderRadius: 8, marginBottom: 12, background: '#fff' }}>
          <div>
            <h2 style={{ fontSize: 15 }}>⚙ Çift ASELSAN LLM Suite Flow & Çift Bağımsız MCP Sunucusu (+1 Port) Ayarları</h2>
            <span className="muted">
              1. MCP (:{mcp?.port || form.mcpPort}) SD Analiz akışına, 2. MCP (+1 → :{va01Mcp?.port || form.va01McpPort}) VA01 Eksiklik Günlüğü & Python Kod Düzeltme akışına hizmet verir.
            </span>
          </div>
          <button className="btn" onClick={onClose}>Kapat ✕</button>
        </div>

        {/* Port Eşleşmesi Özeti (Örn: 5001 -> 5002 veya 5101 -> 5102) */}
        <div className="panel" style={{ padding: '10px 14px' }}>
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between' }}>
            <div style={{ fontSize: 12.5 }}>
              <b>🔌 Bağımsız MCP Port Çifti (+1 Kuralı):</b>{' '}
              <span className="muted">İlk MCP portuna otomatik +1 eklenerek 2. VA01 MCP portu oluşturulur (örn: 5001 → 5002).</span>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                <b>1. MCP Port:</b>
                <input
                  type="number"
                  style={{ width: 86 }}
                  value={form.mcpPort}
                  onChange={(e) => {
                    const p = Number(e.target.value) || 5001;
                    setForm((prev) => ({ ...prev, mcpPort: p, va01McpPort: p + 1 }));
                  }}
                />
              </label>
              <span>→</span>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                <b>2. VA01 MCP (+1):</b>
                <input
                  type="number"
                  style={{ width: 86 }}
                  value={form.va01McpPort}
                  onChange={(e) => setF('va01McpPort', e.target.value)}
                />
              </label>
              <button
                type="button"
                className="btn"
                onClick={() => setForm((prev) => ({ ...prev, mcpPort: 5001, va01McpPort: 5002 }))}
              >
                5001 / 5002 Yap
              </button>
            </div>
          </div>
        </div>

        {/* 1. Bağımsız SD MCP Sunucu Bilgileri */}
        <div className="panel">
          <div className="panel-head">
            <h2>1. Bağımsız SD Analiz MCP Sunucusu (Port: {mcp?.port || '...'})</h2>
            <span className="badge green">✓ Aktif — DataFrame & SQL Hazır</span>
          </div>
          <div style={{ padding: 14, display: 'grid', gap: 10 }}>
            <div>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>1. LLM Suite Flow → "MCP Tools" Bileşenine Girilecek Adresler:</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
                <span className="badge blue">SSE URL</span>
                <span className="code-pill">{mcp?.sseUrl || '...'}</span>
                <button className="btn" onClick={() => kopyala(mcp?.sseUrl, '1. MCP SSE URL kopyalandı')}>Kopyala</button>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <span className="badge gray">Streamable HTTP</span>
                <span className="code-pill">{mcp?.streamableUrl || '...'}</span>
                <button className="btn" onClick={() => kopyala(mcp?.streamableUrl, '1. MCP Streamable HTTP URL kopyalandı')}>Kopyala</button>
                {mcp?.langflowJson && (
                  <button className="btn" onClick={() => kopyala(mcp.langflowJson, '1. Langflow MCP JSON kopyalandı')}>
                    📋 Langflow MCP JSON Kopyala
                  </button>
                )}
              </div>
            </div>

            <div>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>Sunulan SD Analiz Araçları ({mcp?.araclar?.length || 0}):</div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                {(mcp?.araclar || []).map((a) => (
                  <span key={a} className="badge blue" style={{ fontFamily: 'Consolas, monospace' }}>{a}</span>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <button className="btn" disabled={busy} onClick={() => mcpDene('sd_talep_listesi')}>
                  ▶ Canlı Test: sd_talep_listesi
                </button>
                <input
                  placeholder="Örnek süreç no (örn: 20609365)"
                  value={ornekSurec}
                  onChange={(e) => setOrnekSurec(e.target.value)}
                  style={{ width: 190 }}
                />
                <button className="btn" disabled={busy || !ornekSurec} onClick={() => mcpDene('sd_kalemler_dataframe')}>
                  ▶ sd_kalemler_dataframe
                </button>
                <button className="btn" disabled={busy || !ornekSurec} onClick={() => mcpDene('sd_eksik_alan_analizi')}>
                  ▶ sd_eksik_alan_analizi
                </button>
              </div>
              {mcpOnizleme && (
                <div className="ai-box" style={{ marginTop: 8, maxHeight: 180 }}>{mcpOnizleme}</div>
              )}
            </div>
          </div>
        </div>

        {/* 2. Bağımsız VA01 Eksiklik Günlüğü & Betik Onarım MCP Sunucusu (+1 Port) */}
        <div className="panel" style={{ borderColor: '#c7d2fe' }}>
          <div className="panel-head" style={{ background: '#eef2ff' }}>
            <h2>2. Bağımsız VA01 Kod Düzeltme & Eksiklik Günlüğü MCP Sunucusu (+1 Port: {va01Mcp?.port || '...'})</h2>
            <span className="badge purple">✓ Aktif — VA01 Telemetri & Kayıt Yasağı Korumalı</span>
          </div>
          <div style={{ padding: 14, display: 'grid', gap: 10 }}>
            <div>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>2. LLM Suite Kod Düzeltme Flow'u → "MCP Tools" Bileşenine Girilecek Adresler:</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
                <span className="badge purple">SSE URL (+1)</span>
                <span className="code-pill">{va01Mcp?.sseUrl || '...'}</span>
                <button className="btn" onClick={() => kopyala(va01Mcp?.sseUrl, '2. VA01 MCP SSE URL kopyalandı')}>Kopyala</button>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <span className="badge gray">Streamable HTTP</span>
                <span className="code-pill">{va01Mcp?.streamableUrl || '...'}</span>
                <button className="btn" onClick={() => kopyala(va01Mcp?.streamableUrl, '2. VA01 MCP Streamable HTTP URL kopyalandı')}>Kopyala</button>
                {va01Mcp?.langflowJson && (
                  <button className="btn" onClick={() => kopyala(va01Mcp.langflowJson, '2. VA01 Langflow MCP JSON kopyalandı')}>
                    📋 2. MCP Langflow JSON Kopyala
                  </button>
                )}
              </div>
            </div>

            <div>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>2. MCP Sunucusundaki VA01 & Telemetri Araçları ({va01Mcp?.araclar?.length || 0}):</div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                {(va01Mcp?.araclar || []).map((a) => (
                  <span key={a} className="badge purple" style={{ fontFamily: 'Consolas, monospace' }}>{a}</span>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <button className="btn" disabled={busy} onClick={() => va01McpDene('va01_sap_alan_sozlugu')}>
                  ▶ va01_sap_alan_sozlugu
                </button>
                <button className="btn" disabled={busy} onClick={() => va01McpDene('va01_son_calisma_logu')}>
                  ▶ va01_son_calisma_logu (Popup/Sbar/Eksiklik)
                </button>
                <button className="btn" disabled={busy} onClick={() => va01McpDene('va01_aktif_betik_getir')}>
                  ▶ va01_aktif_betik_getir (va01_fill.py)
                </button>
              </div>
              {va01McpOnizleme && (
                <div className="ai-box" style={{ marginTop: 8, maxHeight: 180 }}>{va01McpOnizleme}</div>
              )}
            </div>
          </div>
        </div>

        {/* 3. 1. ASELSAN LLM Suite Flow Ayarları (SD Analiz & Yorum) */}
        <div className="panel">
          <div className="panel-head">
            <h2>3. 1. ASELSAN LLM Suite Flow — SD Veri & Eksik Yorumlama Akışı</h2>
            <button className="btn" disabled={busy} onClick={baglantiTest}>
              ⚡ 1. Akışı Test Et
            </button>
          </div>
          <div className="form-grid">
            <label>
              Base URL
              <input value={form.baseUrl} onChange={(e) => setF('baseUrl', e.target.value)} placeholder="https://llmsuiteflow.aiplatform.aselsan.com.tr" />
            </label>
            <label>
              1. Flow ID (SD Analiz Akışı)
              <input value={form.flowId} onChange={(e) => setF('flowId', e.target.value)} placeholder="c16ecc83-ff64-4fc7-bb52-0f594beaf70a" />
            </label>
            <label>
              1. Flow API Key (x-api-key)
              <input type="password" value={form.apiKey} onChange={(e) => setF('apiKey', e.target.value)} placeholder="sk-..." />
            </label>
            <label>
              Zaman Aşımı (sn)
              <input type="number" min={30} max={1800} value={form.timeoutSec} onChange={(e) => setF('timeoutSec', e.target.value)} />
            </label>
            <label>
              ChatInput Bileşen ID (Standart akış için boş bırakın!)
              <input value={form.chatInputId} onChange={(e) => setF('chatInputId', e.target.value)} placeholder="Boş bırakın (400 hatasını önler)" />
            </label>
            <label style={{ justifyContent: 'center' }}>
              <span>Kurumsal SSL Sertifikası</span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 500, marginTop: 6 }}>
                <input type="checkbox" checked={!form.sslDogrula} onChange={(e) => setF('sslDogrula', !e.target.checked)} />
                İç ağ SSL sertifika doğrulamasını esnet
              </span>
            </label>
          </div>
          {testSonuc && (
            <div style={{ padding: '0 14px 12px' }}>
              <div className={`rule-item ${testSonuc.ok ? '' : 'Kirmizi'}`} style={testSonuc.ok ? { borderLeftColor: '#059669', background: '#ecfdf5' } : undefined}>
                <h4>{testSonuc.ok ? `✓ 1. Flow Bağlantısı Başarılı (${testSonuc.sureMs || 0} ms)` : '✕ 1. Flow Bağlantı Hatası'}</h4>
                <p style={{ whiteSpace: 'pre-wrap' }}>{testSonuc.metin}</p>
              </div>
            </div>
          )}
        </div>

        {/* 4. 2. ASELSAN LLM Suite Flow — VA01 Kod Betiği Düzeltme & Yeniden Deneme Akışı */}
        <div className="panel" style={{ borderColor: '#c7d2fe' }}>
          <div className="panel-head" style={{ background: '#eef2ff' }}>
            <div>
              <h2>4. 2. ASELSAN LLM Suite Flow — VA01 Eksiklik Günlüğü & Python Kod Düzeltme Akışı</h2>
              <span className="muted">Farklı Flow ID ve Farklı API Key kullanır; çıktı olarak yalnızca tam güncellenmiş Python betiğini döndürür (Kayıt yasağı zorunludur).</span>
            </div>
            <button className="btn" disabled={busy} onClick={va01FlowBaglantiTest}>
              ⚡ 2. VA01 Kod Akışını Test Et
            </button>
          </div>
          <div className="form-grid">
            <label>
              2. Flow Base URL
              <input value={form.va01FlowBaseUrl} onChange={(e) => setF('va01FlowBaseUrl', e.target.value)} placeholder="https://llmsuiteflow.aiplatform.aselsan.com.tr" />
            </label>
            <label>
              2. Flow ID (Coding Assistant / Betik Onarım Akışı)
              <input value={form.va01FlowId} onChange={(e) => setF('va01FlowId', e.target.value)} placeholder="2. akışın Flow ID değeri..." />
            </label>
            <label>
              2. Flow API Key (Farklı x-api-key)
              <input type="password" value={form.va01FlowApiKey} onChange={(e) => setF('va01FlowApiKey', e.target.value)} placeholder="2. akışın API anahtarı..." />
            </label>
            <label>
              2. Flow Zaman Aşımı (sn) & Maks. Otomatik Düzeltme
              <div style={{ display: 'flex', gap: 6 }}>
                <input style={{ width: '58%' }} type="number" min={30} max={1800} value={form.va01FlowTimeoutSec} onChange={(e) => setF('va01FlowTimeoutSec', e.target.value)} />
                <input style={{ width: '42%' }} type="number" min={1} max={5} value={form.va01OtoDuzeltMaxDeneme} onChange={(e) => setF('va01OtoDuzeltMaxDeneme', e.target.value)} title="Maksimum otomatik düzeltme + tekrar deneme sayısı" />
              </div>
            </label>
            <label>
              2. Flow ChatInput ID (Standart akış için boş bırakın!)
              <input value={form.va01FlowChatInputId} onChange={(e) => setF('va01FlowChatInputId', e.target.value)} placeholder="Boş bırakın" />
            </label>
            <label style={{ justifyContent: 'center' }}>
              <span>Otomatik Self-Healing (Hata Alınca Onar & Tekrar Dene)</span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, marginTop: 6 }}>
                <input type="checkbox" checked={form.va01OtoDuzeltAktif} onChange={(e) => setF('va01OtoDuzeltAktif', e.target.checked)} />
                VA01 hatasında/eksiğinde betiği otomatik düzeltip tekrar dene
              </span>
            </label>
          </div>
          {va01TestSonuc && (
            <div style={{ padding: '0 14px 12px' }}>
              <div className={`rule-item ${va01TestSonuc.ok ? '' : 'Kirmizi'}`} style={va01TestSonuc.ok ? { borderLeftColor: '#4f46e5', background: '#eef2ff' } : undefined}>
                <h4>
                  {va01TestSonuc.ok
                    ? `✓ 2. VA01 Kod Akışı Başarılı (${va01TestSonuc.sureMs || 0} ms${va01TestSonuc.model ? ` · ${va01TestSonuc.model}` : ''})`
                    : '✕ 2. VA01 Kod Akışı Bağlantı Hatası'}
                </h4>
                <pre style={{ margin: '6px 0 0', whiteSpace: 'pre-wrap', fontFamily: 'Consolas, monospace', fontSize: 12 }}>
                  {va01TestSonuc.metin}
                </pre>
              </div>
            </div>
          )}
        </div>

        {/* 5. Doğrudan ASELSAN AI (aselixai) Model & Endpoint Ayarları */}
        <div className="panel">
          <div className="panel-head">
            <h2>5. Doğrudan ASELSAN AI (aselixai) Modelleri (Hızlı Denetim / Sözleşme / Mail İçin)</h2>
            <div style={{ display: 'flex', gap: 6 }}>
              <button className="btn" type="button" onClick={() => setF('aiApiUrl', 'https://api.aselixai.aselsan.com.tr/v1')}>
                Milli Ağ URL
              </button>
              <button className="btn" type="button" onClick={() => setF('aiApiUrl', 'https://agate.aselsan.com.tr/send/milli/api.aselixai/v1')}>
                Aynet Ağı URL
              </button>
              <button className="btn" type="button" disabled={busy} onClick={canliModelleriGetir}>
                ↻ /models Listele
              </button>
            </div>
          </div>
          <div className="form-grid">
            <label>
              AI API URL (/chat/completions, /models, /rerank, /embeddings)
              <input value={form.aiApiUrl} onChange={(e) => setF('aiApiUrl', e.target.value)} placeholder="https://api.aselixai.aselsan.com.tr/v1" />
            </label>
            <label>
              Aktif Model Seçimi
              <input list="aselixai-models" value={form.aiModel} onChange={(e) => setF('aiModel', e.target.value)} placeholder="Qwen3-Next-80B-A3B-Instruct" />
              <datalist id="aselixai-models">
                {modeller.map((m) => <option key={m} value={m} />)}
              </datalist>
            </label>
            <label>
              AI API Key (Bearer)
              <input type="password" value={form.aiApiKey} onChange={(e) => setF('aiApiKey', e.target.value)} placeholder="Bearer API Key..." />
            </label>
          </div>
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button className="btn primary" disabled={busy} onClick={kaydet}>
            💾 Tüm Ayarları Kaydet (SD/.env)
          </button>
        </div>
      </div>
    </div>
  );
}

function parseJsonSafe(v, fallback) {
  if (v == null) return fallback;
  if (typeof v === 'object') return v;
  try { return JSON.parse(v); } catch { return fallback; }
}

function Va01TelemetriRaporu({ sonuc }) {
  if (!sonuc) return null;
  const popuplar = parseJsonSafe(sonuc.popuplar, []);
  const sistemMesajlari = parseJsonSafe(sonuc.sistemMesajlari ?? sonuc.sistem_mesajlari, []);
  const eksiklik = parseJsonSafe(sonuc.eksiklikGunlugu ?? sonuc.eksiklik_gunlugu, {});
  const denemeler = Array.isArray(sonuc.denemeGecmisi) ? sonuc.denemeGecmisi : [];
  const doldurulan = parseJsonSafe(sonuc.doldurulan, []);
  const uyarilar = parseJsonSafe(sonuc.uyarilar, []);
  const kalanEksikler = Array.isArray(eksiklik?.kalanEksikler) ? eksiklik.kalanEksikler : [];
  const otomatikGiderilen = Array.isArray(eksiklik?.otomatikGiderilen) ? eksiklik.otomatikGiderilen : [];
  const ok = Boolean(sonuc.ok ?? sonuc.basarili);
  const durumCubugu = sonuc.sapDurumCubugu ?? sonuc.sap_durum_cubugu;
  const pythonHatasi = sonuc.pythonHatasi ?? sonuc.python_hatasi;

  return (
    <div style={{ padding: '0 14px 14px', display: 'grid', gap: 10 }}>
      {/* Ana Sonuç & Kayıt Yasağı Rozeti */}
      <div
        className={`rule-item ${ok ? '' : 'Kirmizi'}`}
        style={ok ? { borderLeftColor: '#059669', background: '#ecfdf5' } : undefined}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h4 style={{ margin: 0 }}>
            {ok ? '✓ ' : '✕ '}
            {sonuc.mesaj || (ok ? 'SAP VA01 taslağı dolduruldu.' : 'VA01 çalışmasında hata oluştu.')}
          </h4>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {sonuc.hataKodu && <span className="badge red">Kod: {sonuc.hataKodu}</span>}
            {sonuc.aiDuzeltmeYapildi && <span className="badge purple">🤖 2. Flow ile Betik Onarıldı</span>}
            <span className="badge amber">🔒 Kayıt Yapılmadı (Taslak)</span>
          </div>
        </div>
        {sonuc.aiDuzeltmeNotu && (
          <p style={{ marginTop: 6, color: '#4338ca', fontWeight: 600 }}>🤖 AI Onarım Notu: {sonuc.aiDuzeltmeNotu}</p>
        )}
        {durumCubugu && <p style={{ marginTop: 6 }}><b>SAP Durum Çubuğu (sbar):</b> {durumCubugu}</p>}
        {doldurulan.length > 0 && <p style={{ marginTop: 4 }}><b>Doldurulan Alanlar ({doldurulan.length}):</b> {doldurulan.join(' · ')}</p>}
        {uyarilar.map((u, idx) => <p key={idx} style={{ color: '#b45309', marginTop: 3 }}>⚠ {u}</p>)}
      </div>

      {/* Çoklu Deneme & Self-Healing Zaman Çizelgesi */}
      {(denemeler.length > 1 || denemeler.some((d) => d.aiNotu)) && (
        <div className="panel" style={{ margin: 0, padding: 12, background: '#f8fafc' }}>
          <div style={{ fontWeight: 700, marginBottom: 6 }}>🔄 Otomatik Hata Giderme & Tekrar Deneme Süreci ({denemeler.length} Deneme)</div>
          <div style={{ display: 'grid', gap: 6 }}>
            {denemeler.map((d) => (
              <div key={d.denemeNo} style={{ fontSize: 12.5, padding: '6px 10px', borderRadius: 6, background: '#fff', border: '1px solid #e2e8f0' }}>
                <b>Deneme #{d.denemeNo}:</b>{' '}
                <span className={`badge ${d.ok ? 'green' : 'red'}`}>{d.ok ? 'Başarılı' : d.hataKodu || 'Hata'}</span>{' '}
                <span>{d.mesaj}</span>
                {d.kalanEksikSayisi > 0 && <span className="badge amber" style={{ marginLeft: 6 }}>Kalan Eksik: {d.kalanEksikSayisi}</span>}
                {d.aiNotu && <div style={{ color: '#4338ca', marginTop: 3 }}>↳ 🤖 2. Flow: {d.aiNotu}</div>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* SAP Eksiklik Günlüğü (Düzenle -> Eksiklik günlüğü / Ctrl+F8) */}
      {(eksiklik?.kontrolEdildi || kalanEksikler.length > 0 || otomatikGiderilen.length > 0) && (
        <div className="panel" style={{ margin: 0 }}>
          <div className="panel-head" style={{ background: kalanEksikler.length > 0 ? '#fffbeb' : '#ecfdf5' }}>
            <h2>📋 SAP VA01 Eksiklik Günlüğü (Ctrl+F8) Raporu</h2>
            <div style={{ display: 'flex', gap: 6 }}>
              {eksiklik?.belgeTam && <span className="badge green">✓ SAP Belgesi Eksiksiz</span>}
              {otomatikGiderilen.length > 0 && <span className="badge blue">✓ Otomatik Tamamlanan: {otomatikGiderilen.length}</span>}
              {kalanEksikler.length > 0 && <span className="badge red">⚠ Kalan Eksik: {kalanEksikler.length}</span>}
            </div>
          </div>
          <div style={{ padding: 12, display: 'grid', gap: 8 }}>
            {otomatikGiderilen.length > 0 && (
              <div>
                <div style={{ fontWeight: 700, color: '#047857', marginBottom: 4 }}>✓ VA01 İçinde Otomatik Tamamlanan Eksikler:</div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {otomatikGiderilen.map((g, i) => (
                    <span key={i} className="badge green">
                      {g.alan || g.teknikAlan || 'Alan'} → {g.girilenDeger}
                    </span>
                  ))}
                </div>
              </div>
            )}
            {kalanEksikler.length > 0 ? (
              <div className="table-wrap" style={{ maxHeight: 190 }}>
                <table>
                  <thead>
                    <tr>
                      <th>Kalem / Muhatap</th>
                      <th>Eksik Alan Tanımı</th>
                      <th>Tablo / Teknik Alan</th>
                      <th>Durum / Grup</th>
                    </tr>
                  </thead>
                  <tbody>
                    {kalanEksikler.map((e, i) => (
                      <tr key={i}>
                        <td>{e.kalemNo || e.VBELP || '000000'}</td>
                        <td><b>{e.alanTanimi || e.FTEXT || e.icerik || '-'}</b></td>
                        <td><code>{[e.tablo || e.TABNM, e.teknikAlan || e.FDNAM].filter(Boolean).join('-')}</code></td>
                        <td>{e.durumGrubu || e.FEHGR || '-'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div style={{ fontSize: 12.5, color: '#065f46' }}>
                ✓ SAP Eksiklik Günlüğünde açık/eksik zorunlu alan kalmadı.
              </div>
            )}
          </div>
        </div>
      )}

      {/* Yakalanan SAP Popupları & Sistem Durum Çubuğu (sbar) Mesajları */}
      {(popuplar.length > 0 || sistemMesajlari.length > 0) && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(310px, 1fr))', gap: 10 }}>
          <div className="panel" style={{ margin: 0 }}>
            <div className="panel-head">
              <h2>🪟 Yakalanan SAP Popupları ({popuplar.length})</h2>
            </div>
            {popuplar.length === 0 ? (
              <div className="empty" style={{ padding: 12, fontSize: 12 }}>Popup çıkmadı</div>
            ) : (
              <div style={{ padding: 10, display: 'grid', gap: 6, maxHeight: 200, overflowY: 'auto' }}>
                {popuplar.map((p, i) => (
                  <div key={i} style={{ fontSize: 12, padding: '6px 8px', background: '#f8fafc', borderRadius: 6, border: '1px solid #e2e8f0' }}>
                    <div style={{ fontWeight: 700 }}>
                      [{p.pencere || 'wnd[1]'}] {p.baslik || 'SAP Penceresi'}{' '}
                      <small className="muted">({p.adim || '-'} · {p.aksiyon || 'Enter'})</small>
                    </div>
                    {(p.metin || p.icerik) && <div style={{ color: '#334155', marginTop: 2 }}>{p.metin || p.icerik}</div>}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="panel" style={{ margin: 0 }}>
            <div className="panel-head">
              <h2>💬 SAP Sistem / Durum Çubuğu Mesajları ({sistemMesajlari.length})</h2>
            </div>
            {sistemMesajlari.length === 0 ? (
              <div className="empty" style={{ padding: 12, fontSize: 12 }}>Sistem mesajı kaydedilmedi</div>
            ) : (
              <div style={{ padding: 10, display: 'grid', gap: 6, maxHeight: 200, overflowY: 'auto' }}>
                {sistemMesajlari.map((m, i) => {
                  const tip = (m.tip || 'I').toUpperCase();
                  const cls = tip === 'E' || tip === 'A' ? 'red' : tip === 'W' ? 'amber' : 'blue';
                  return (
                    <div key={i} style={{ fontSize: 12, padding: '6px 8px', background: '#f8fafc', borderRadius: 6, border: '1px solid #e2e8f0' }}>
                      <span className={`badge ${cls}`} style={{ marginRight: 6 }}>{tip}{m.kod ? ` · ${m.kod}` : ''}</span>
                      <b>{m.adim || '-'}:</b> {m.metin || m.mesaj || m.icerik || ''}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Python Traceback / İstisna Detayı */}
      {pythonHatasi && (
        <details className="panel" style={{ margin: 0, padding: '8px 12px' }}>
          <summary style={{ cursor: 'pointer', fontWeight: 700, color: '#be123c', fontSize: 12.5 }}>
            🐍 Python / SAP COM Hata İzi Detayı (Görmek için tıklayın)
          </summary>
          <pre style={{ marginTop: 8, whiteSpace: 'pre-wrap', fontSize: 11.5, background: '#0f172a', color: '#f8fafc', padding: 10, borderRadius: 6, maxHeight: 220, overflowY: 'auto' }}>
            {pythonHatasi}
          </pre>
        </details>
      )}
    </div>
  );
}

function TalepDetay({ surecNo, health, onClose, onRefresh, onOpenSettings }) {
  const [data, setData] = useState(null);
  const [sekme, setSekme] = useState('kontrol');
  const [istisnaNotu, setIstisnaNotu] = useState('');
  const [onaylayan, setOnaylayan] = useState('');
  const [girilenSdNo, setGirilenSdNo] = useState('');
  const [busy, setBusy] = useState(false);

  // AI & LLM Suite (MCP) state
  const [aiCikti, setAiCikti] = useState('');
  const [aiBaslik, setAiBaslik] = useState('AI / LLM Suite Çıktısı');
  const [kurallariDahilEt, setKurallariDahilEt] = useState(false); // Varsayılan: Bağımsız AI Yorumu (kural setimiz hariç)
  const [aiGorunum, setAiGorunum] = useState('zengin'); // 'zengin' | 'koyu' | 'ham'
  const [llmEkTalimat, setLlmEkTalimat] = useState('');
  const [llmVeriyiEkle, setLlmVeriyiEkle] = useState(false);
  const [sozMetin, setSozMetin] = useState('');
  const [sozFile, setSozFile] = useState(null);
  const [mailHedef, setMailHedef] = useState('talep_eden');
  const [mailEkNot, setMailEkNot] = useState('');

  // SAP VA01 state
  const [va01Form, setVa01Form] = useState(BOS_VA01);
  const [sapUser, setSapUser] = useState('');
  const [sapPassword, setSapPassword] = useState('');
  const [reuseOpenSession, setReuseOpenSession] = useState(true);
  const [checkIncompletionLog, setCheckIncompletionLog] = useState(true);
  const [otoAiDuzelt, setOtoAiDuzelt] = useState(true);
  const [va01Sonuc, setVa01Sonuc] = useState(null);
  const [aiOnarTalimat, setAiOnarTalimat] = useState('');
  const [betikAcik, setBetikAcik] = useState(false);
  const [betikBilgi, setBetikBilgi] = useState(null);

  const yukle = useCallback(() => {
    api.talep(surecNo)
      .then((d) => {
        setData(d);
        setIstisnaNotu(d.onay?.istisna_notu || '');
        setOnaylayan(d.onay?.onaylayan || '');
        setGirilenSdNo(d.onay?.girilen_sd_no || '');
        if (d.va01Varsayilan) {
          const v = d.va01Varsayilan;
          setVa01Form({
            siparisVeren: v.siparisVeren || '',
            maliTeslimAlan: v.maliTeslimAlan || '',
            sonKullanici: v.sonKullanici || v.siparisVeren || '',
            sasNo: v.sasNo || '',
            sasTarihi: v.sasTarihi || '',
            istenenTeslimTarihi: v.istenenTeslimTarihi || '',
            aselsanSozlesmeNo: v.aselsanSozlesmeNo || 'SS',
            crmTeklifNo: v.crmTeklifNo || '',
            faturaTipi: v.faturaTipi || 'M',
            orijinalSozlesmeTutari: v.orijinalSozlesmeTutari || '',
            sozlesmeImzaTarihi: v.sozlesmeImzaTarihi || '',
            sozlesmeBaslangic: v.sozlesmeBaslangic || '',
            sozlesmeBitis: v.sozlesmeBitis || '',
            odemeKosulu: v.odemeKosulu || '',
            inco1: v.inco1 || '',
            inco2: v.inco2 || '',
            paraBirimi: v.paraBirimi || '',
            satisOrg: v.satisOrganizasyonu || '9990',
            dagitimKanali: v.dagitimKanali || '10',
            bolum: v.bolum || '10',
            uretimYeri: v.uretimYeri === '9999' ? '' : (v.uretimYeri || ''),
            siparisNedeni: v.siparisNedeni || '',
            zorlaKalemTipi: Boolean(v.zorlaKalemTipi),
          });
        }
        if (d.aiGecmis?.length && !aiCikti) setAiCikti(d.aiGecmis[0].sonuc_metni);
      })
      .catch((e) => toast.error(e.message));
  }, [surecNo]);

  useEffect(() => { yukle(); }, [yukle]);

  const setF = (k, v) => setVa01Form((p) => ({ ...p, [k]: v }));

  const t = data?.talep;
  const kalemler = data?.kalemler || [];
  const kontrol = data?.kontrol;
  const toplam = kalemler.reduce((a, k) => a + (Number(k.miktar) || 0) * (Number(k.birim_fiyat) || 0), 0);

  const onaylaKaydet = async (onayla) => {
    setBusy(true);
    try {
      const r = await api.onayla(surecNo, { onayla, onaylayan, istisnaNotu, girilenSdNo });
      toast.success(r.mesaj);
      yukle();
      onRefresh();
    } catch (e) { toast.error(e.message); }
    finally { setBusy(false); }
  };

  const calistirLlmSuiteMcp = async () => {
    setBusy(true);
    try {
      const r = await api.llmSuiteAnaliz(surecNo, {
        ekTalimat: llmEkTalimat,
        veriyiEkle: llmVeriyiEkle,
        kurallariDahilEt,
      });
      setAiBaslik(`${r.baslik || 'ASELSAN LLM Suite Yorumu'} — ${(r.sureMs / 1000).toFixed(1)} sn`);
      setAiCikti(r.yanit);
      toast.success('LLM Suite (MCP) SD yorumu alındı!');
      yukle();
      onRefresh();
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const onizleMcpDataFrame = async () => {
    setBusy(true);
    try {
      const r = await api.mcpAracDene('sd_talep_dataframe', {
        surec_no: surecNo,
        format: 'markdown',
        kurallari_dahil_et: kurallariDahilEt,
      });
      setAiBaslik(`MCP DataFrame Önizleme (Süreç ${surecNo} — ${kurallariDahilEt ? 'Kural Setli' : 'Saf Veri'})`);
      setAiCikti(r.metin || '');
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const calistirAiDenetim = async () => {
    setBusy(true);
    try {
      const r = await api.aiDenetim(surecNo, {
        kurallariDahilEt,
        ekTalimat: llmEkTalimat,
      });
      setAiBaslik(`${r.baslik || 'AI Yorumu'} (${r.model || ''})`);
      setAiCikti(r.yanit);
      toast.success(kurallariDahilEt ? 'Şartname kural setli denetim tamamlandı.' : 'Bağımsız AI yorumu tamamlandı.');
      yukle();
      onRefresh();
    } catch (e) { toast.error(e.message); }
    finally { setBusy(false); }
  };

  const bicimliKopyala = async () => {
    try {
      const html = `<div style="font-family:'Segoe UI',sans-serif;font-size:13.5px;line-height:1.6;color:#1e293b">${markdownToSafeHtml(aiCikti)}</div>`;
      if (navigator.clipboard && window.ClipboardItem) {
        await navigator.clipboard.write([
          new window.ClipboardItem({
            'text/html': new Blob([html], { type: 'text/html' }),
            'text/plain': new Blob([aiCikti], { type: 'text/plain' }),
          }),
        ]);
        toast.success('Fontlar, kalınlıklar, tablolar ve emojilerle birlikte biçimli kopyalandı!');
      } else {
        await navigator.clipboard.writeText(aiCikti);
        toast.success('Panoya kopyalandı.');
      }
    } catch {
      navigator.clipboard.writeText(aiCikti);
      toast.success('Metin olarak panoya kopyalandı.');
    }
  };

  const calistirSozlesmeKiyas = async () => {
    setBusy(true);
    try {
      const r = await api.aiSozlesmeKiyas(surecNo, { file: sozFile, metin: sozMetin });
      setAiCikti(r.yanit);
      toast.success('Sözleşme çapraz kontrolü tamamlandı.');
      yukle();
    } catch (e) { toast.error(e.message); }
    finally { setBusy(false); }
  };

  const calistirMailTaslak = async () => {
    setBusy(true);
    try {
      const r = await api.aiMailTaslak(surecNo, { hedef: mailHedef, ekNot: mailEkNot });
      setAiCikti(r.yanit);
      toast.success('E-posta taslağı hazırlandı.');
      yukle();
    } catch (e) { toast.error(e.message); }
    finally { setBusy(false); }
  };

  const va01AlanlariniKaydet = async () => {
    setBusy(true);
    try {
      await api.va01Kaydet(surecNo, va01Form);
      toast.success('VA01 başlık ve muhatap alanları kaydedildi.');
    } catch (err) { toast.error(err.message); }
    finally { setBusy(false); }
  };

  const vbsIndir = async () => {
    if (!va01Form.siparisVeren.trim()) {
      toast.error('SAP VA01 için önce Sipariş Veren (Müşteri Kodu, örn: 601607) alanını doldurun.');
      return;
    }
    try {
      await api.va01Kaydet(surecNo, {
        ...va01Form,
        maliTeslimAlan: va01Form.maliTeslimAlan.trim() || va01Form.siparisVeren.trim(),
      });
      window.location.href = api.va01VbsUrl(surecNo);
    } catch (err) { toast.error(err.message); }
  };

  const betikBilgisiYukle = async (ac = true) => {
    try {
      const b = await api.va01Betik();
      setBetikBilgi(b);
      if (ac) setBetikAcik(true);
    } catch (err) {
      toast.error(err.message);
    }
  };

  const betigiFabrikayaSifirla = async () => {
    setBusy(true);
    try {
      const r = await api.va01BetikSifirla();
      toast.success(r.mesaj || 'Orijinal betiğe dönüldü.');
      await betikBilgisiYukle(true);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  };

  const va01AiOnarCalistir = async (tekrarDene = false) => {
    setBusy(true);
    try {
      const guncelOverride = {
        ...va01Form,
        maliTeslimAlan: va01Form.maliTeslimAlan.trim() || va01Form.siparisVeren.trim(),
      };
      const r = await api.va01AiOnar(surecNo, {
        ekTalimat: aiOnarTalimat,
        tekrarDene,
        sapUser,
        sapPassword,
        reuseOpenSession,
        override: guncelOverride,
      });
      toast.success(r.mesaj || '2. Flow ile Python betiği güncellendi!');
      if (r.betik) setBetikBilgi(r.betik);
      if (r.tekrarSonucu) setVa01Sonuc(r.tekrarSonucu);
      yukle();
      onRefresh();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  };

  const va01Baslat = async (e) => {
    e.preventDefault();
    if (!va01Form.siparisVeren.trim()) {
      toast.error('Sipariş Veren boş bırakılamaz! Müşteri kodunu (örn: 601607) veya müşteri adını girin.');
      return;
    }
    const guncelOverride = {
      ...va01Form,
      maliTeslimAlan: va01Form.maliTeslimAlan.trim() || va01Form.siparisVeren.trim(),
    };
    setBusy(true);
    setVa01Sonuc(null);
    try {
      const r = await api.va01Ac(surecNo, {
        sapUser,
        sapPassword,
        reuseOpenSession,
        checkIncompletionLog,
        otoAiDuzelt,
        override: guncelOverride,
      });
      setVa01Sonuc(r);
      setSapPassword('');
      if (r.ok) {
        toast.success(
          r.aiDuzeltmeYapildi
            ? '2. AI Flow betiği onardı ve SAP VA01 ekranı başarıyla dolduruldu (kaydedilmedi)!'
            : 'SAP VA01 ekranı ve Eksiklik Günlüğü kontrolü tamamlandı (kaydedilmedi).'
        );
      } else {
        toast.error(r.mesaj || 'VA01 çalışmasında hata oluştu — telemetri detaylarını aşağıda inceleyebilirsiniz.');
      }
      yukle();
      onRefresh();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  };

  const et = KONTROL_ETIKET[kontrol?.genelDurum] || { cls: 'gray', text: '-' };
  const svBos = !va01Form.siparisVeren.trim();

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="panel-head" style={{ borderRadius: 10, marginBottom: 12, background: '#fff' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h2 style={{ fontSize: 16 }}>Süreç {surecNo} {t?.belge_no ? `— ${t.belge_no}` : ''}</h2>
            <span className={`badge ${et.cls}`}>{et.text}</span>
            {data?.onay?.va01_acildi_mi && <span className="badge green">SAP VA01 Açıldı</span>}
          </div>
          <button className="btn" onClick={onClose}>Kapat ✕</button>
        </div>

        <div className="tabs">
          <button className={`tab ${sekme === 'kontrol' ? 'active' : ''}`} onClick={() => setSekme('kontrol')}>
            1. Kural Kontrolü & Onay ({kontrol?.bulgular?.length || 0})
          </button>
          <button className={`tab ${sekme === 'baslik' ? 'active' : ''}`} onClick={() => setSekme('baslik')}>
            2. Başlık & Kalem Detayları ({kalemler.length})
          </button>
          <button className={`tab ${sekme === 'ai' ? 'active' : ''}`} onClick={() => setSekme('ai')}>
            3. LLM Suite (MCP) & AI Yorum
          </button>
          <button className={`tab ${sekme === 'va01' ? 'active' : ''}`} onClick={() => setSekme('va01')}>
            4. SAP VA01 Aç & Doldur (Kaydetmeden)
          </button>
        </div>

        {!data ? (
          <div className="empty">Yükleniyor...</div>
        ) : sekme === 'kontrol' ? (
          <>
            <div className="panel" style={{ padding: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 10 }}>
                <div>
                  <b>Şartname Kural Motoru Özeti:</b>{' '}
                  <span className="badge red">🔴 Kırmızı: {kontrol.kirmiziSayisi}</span>{' '}
                  <span className="badge orange">🟠 Turuncu: {kontrol.turuncuSayisi}</span>{' '}
                  <span className="badge amber">🟡 Sarı: {kontrol.sariSayisi}</span>
                </div>
                {kontrol.va01Acilabilir && (
                  <button className="btn sap" onClick={() => setSekme('va01')}>
                    → SAP VA01 Doldurma Ekranına Geç
                  </button>
                )}
              </div>

              {kontrol.bulgular.length === 0 ? (
                <div className="rule-item" style={{ borderLeftColor: '#059669', background: '#ecfdf5' }}>
                  <h4>✓ Tüm kurallardan geçti</h4>
                  <p>Hiçbir engel veya uyarı bulunmadı; doğrudan SAP VA01 ekranında açabilirsiniz.</p>
                </div>
              ) : (
                kontrol.bulgular.map((b, i) => (
                  <div key={i} className={`rule-item ${b.seviye}`}>
                    <h4>
                      {b.seviye === 'Kirmizi' ? '🔴 [ENGEL]' : b.seviye === 'Turuncu' ? '🟠 [TURUNCU UYARI]' : '🟡 [SARI UYARI]'}{' '}
                      {b.baslik} <small className="muted">({b.kod})</small>
                    </h4>
                    <p>{b.detay}</p>
                  </div>
                ))
              )}
            </div>

            <div className="panel">
              <div className="panel-head">
                <h2>SD Giriş Onayı / İstisna Kaydı</h2>
                <span className="muted">Kırmızı engel yoksa Turuncu/Sarı uyarıları istisna notuyla onaylayıp VA01 kilidini açabilirsiniz.</span>
              </div>
              <div className="form-grid">
                <label>
                  Onaylayan Kişi
                  <input value={onaylayan} onChange={(e) => setOnaylayan(e.target.value)} placeholder="Ad Soyad / Sicil" />
                </label>
                <label>
                  SAP'de Oluşan SD Belge No (Kaydettikten sonra opsiyonel)
                  <input value={girilenSdNo} onChange={(e) => setGirilenSdNo(e.target.value)} placeholder="Örn: 123999" />
                </label>
                <label style={{ gridColumn: '1 / -1' }}>
                  İstisna / Kontrol Notu (Örn: GSSYM onayı alındı, Hazır edim aynı gün ÜPM ile teyitleşildi vb.)
                  <textarea rows={2} value={istisnaNotu} onChange={(e) => setIstisnaNotu(e.target.value)} placeholder="Uyarıları geçme gerekçesi veya kontrol notu..." />
                </label>
              </div>
              <div style={{ padding: '0 14px 14px', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  className="btn success"
                  disabled={busy || kontrol.kirmiziSayisi > 0}
                  onClick={() => onaylaKaydet(true)}
                >
                  ✓ Onayla & VA01 Girişine İzin Ver
                </button>
                {data.onay?.onay_durumu === 'Onaylandı' && (
                  <button className="btn" disabled={busy} onClick={() => onaylaKaydet(false)}>
                    Onayı Geri Al
                  </button>
                )}
                {kontrol.kirmiziSayisi > 0 && (
                  <span style={{ color: '#be123c', fontWeight: 600, alignSelf: 'center' }}>
                    * {kontrol.kirmiziSayisi} adet Kırmızı engel giderilmeden onay verilemez.
                  </span>
                )}
              </div>
            </div>
          </>
        ) : sekme === 'baslik' ? (
          <>
            <div className="panel">
              <div className="panel-head"><h2>Talep Başlığı Alanları</h2></div>
              {t ? (
                <div className="kv">
                  {TALEP_ALANLARI.map(([k, label, type]) => (
                    <div key={k}>
                      <span>{label}</span>
                      <span className={t[k] ? '' : 'muted'}>{type === 'date' ? fmtDate(t[k]) : t[k] || '— boş —'}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="empty">Bu sürecin talep başlığı raporda yok.</div>
              )}
            </div>
            <div className="panel">
              <div className="panel-head">
                <h2>Kalemler ({kalemler.length})</h2>
                <span>Kalem Toplamı: <b>{fmtNum(toplam)} {kalemler[0]?.para_birimi || ''}</b></span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Kalem</th><th>Üst Kalem</th><th>Malzeme No</th><th className="num">Miktar</th><th>Birim</th>
                      <th className="num">Birim Fiyat</th><th className="num">Tutar</th><th>PYP Öğesi</th><th>İç Sipariş</th>
                      <th>Hazır Edim</th><th>Teslim Tarihi</th><th>Sözleşmesel Teslim</th><th>Garanti</th><th>Kalem Tipi</th>
                    </tr>
                  </thead>
                  <tbody>
                    {kalemler.map((k) => {
                      const ayniGun = k.hazir_edim_tarihi && k.teslim_tarihi && fmtDate(k.hazir_edim_tarihi) === fmtDate(k.teslim_tarihi);
                      return (
                        <tr key={k.id}>
                          <td>{k.kalem_no}</td>
                          <td>{k.ust_kalem || <span className="muted">-</span>}</td>
                          <td><b>{k.malzeme_no || '-'}</b></td>
                          <td className="num">{fmtNum(k.miktar, 3)}</td>
                          <td>{k.olcu_birimi}</td>
                          <td className="num">{fmtNum(k.birim_fiyat)}</td>
                          <td className="num">{fmtNum((Number(k.miktar) || 0) * (Number(k.birim_fiyat) || 0))}</td>
                          <td>{k.pyp_ogesi || <span className="muted">-</span>}</td>
                          <td>{k.ic_siparis || <span className="muted">-</span>}</td>
                          <td style={ayniGun ? { background: '#fef9c3', fontWeight: 700 } : undefined}>{fmtDate(k.hazir_edim_tarihi)}</td>
                          <td style={ayniGun ? { background: '#fef9c3', fontWeight: 700 } : undefined}>{fmtDate(k.teslim_tarihi)}</td>
                          <td>{fmtDate(k.sozlesmesel_teslim_tarihi)}</td>
                          <td>{k.garanti_suresi_ham || '-'}</td>
                          <td>{(k.kalem_tipi || '').trim() || '-'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        ) : sekme === 'ai' ? (
          <>
            <div className="panel">
              <div className="panel-head">
                <h2>ASELSAN LLM Suite (MCP DataFrame) & Yapay Zeka SD Yorum Merkezi</h2>
                <button className="btn" onClick={onOpenSettings}>
                  ⚙ LLM Suite & MCP Ayarları (:{health?.mcpPort || 5101})
                </button>
              </div>

              {/* Kural Seti / Bağımsız Yorum Seçici */}
              <div className="ai-mode-bar">
                <div>
                  <div style={{ fontWeight: 800, fontSize: 12.5, color: '#0f172a' }}>
                    {kurallariDahilEt
                      ? '📋 Şartname Kural Setli Mod Aktif'
                      : '🧠 Bağımsız AI Yorumu Modu Aktif (Kural Setimiz Gönderilmez)'}
                  </div>
                  <div className="muted" style={{ fontSize: 11.5, color: '#475569' }}>
                    {kurallariDahilEt
                      ? 'AI hem ham verileri hem de UGES TYM Şartnamesi kural motoru bulgularımızı birlikte değerlendirir.'
                      : 'AI’a kendi kural listemizi aktarmayız; yalnızca ham talep/kalem DataFrame verisini alıp kendi SAP SD bilgisiyle özgürce yorumlar.'}
                  </div>
                </div>
                <div className="seg-group">
                  <button
                    type="button"
                    className={`seg-btn ${!kurallariDahilEt ? 'active' : ''}`}
                    onClick={() => setKurallariDahilEt(false)}
                  >
                    🧠 Sadece AI Kendi Bilgisiyle Yorumlasın
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${kurallariDahilEt ? 'active' : ''}`}
                    onClick={() => setKurallariDahilEt(true)}
                  >
                    📋 Kural Setimizi de Dahil Et
                  </button>
                </div>
              </div>

              {/* Ana Özellik: LLM Suite Flow + MCP DataFrame Yorumlayıcı */}
              <div className="llmsuite-hero">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <div>
                    <h3 style={{ margin: 0, fontSize: 14, color: '#1e3a8a' }}>
                      ✦ ASELSAN LLM Suite Flow — MCP DataFrame ile SD Yorumu
                    </h3>
                    <small className="muted" style={{ color: '#475569' }}>
                      LLM Suite akışı MCP portundan (<code>:{health?.mcpPort || 5101}</code>) DataFrame verisini çeker; akışta tanımladığınız font, vurgu, tablo ve emojileri koruyarak ekrana getirir.
                    </small>
                  </div>
                  <span className={`badge ${health?.llmSuiteHazir ? 'green' : 'amber'}`}>
                    {health?.llmSuiteHazir ? '✓ Flow Bağlı' : '⚠ Flow ID / API Key Girin'}
                  </span>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 8 }}>
                  <input
                    style={{ flex: '1 1 320px' }}
                    placeholder="Opsiyonel ek soru/odak (hem LLM Suite hem hızlı AI yorumunda kullanılır)..."
                    value={llmEkTalimat}
                    onChange={(e) => setLlmEkTalimat(e.target.value)}
                  />
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600 }}>
                    <input type="checkbox" checked={llmVeriyiEkle} onChange={(e) => setLlmVeriyiEkle(e.target.checked)} />
                    DataFrame'i mesaja da göm (MCP yedek)
                  </label>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button className="btn primary" disabled={busy} onClick={calistirLlmSuiteMcp}>
                    {busy ? 'LLM Suite yanıtı bekleniyor...' : '🚀 LLM Suite (MCP) Yorumunu Getir'}
                  </button>
                  <button className="btn" disabled={busy} onClick={onizleMcpDataFrame}>
                    📊 Gönderilecek DataFrame'i Önizle
                  </button>
                </div>
              </div>

              <div style={{ padding: '0 14px 14px', display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 12 }}>
                <div className="panel" style={{ margin: 0, padding: 12 }}>
                  <h4 style={{ margin: '0 0 6px' }}>
                    1. Doğrudan Model Yorumu ({kurallariDahilEt ? 'Şartname Kurallı' : 'Bağımsız / Kuralsız'})
                  </h4>
                  <p className="muted" style={{ margin: '0 0 10px', whiteSpace: 'normal', color: '#64748b' }}>
                    {kurallariDahilEt
                      ? 'UGES TYM şartname kurallarını ve kalem/BOM/HIZMET yapısını birlikte denetler.'
                      : 'Kural setimizi göndermeden doğrudan modelin kendi SAP SD ve ticari sipariş tecrübesiyle yorum üretir.'}
                  </p>
                  <button className="btn primary" disabled={busy} onClick={calistirAiDenetim}>
                    {busy ? 'Analiz ediliyor...' : kurallariDahilEt ? '✦ Kurallı AI Denetimi Çalıştır' : '🧠 Bağımsız AI Yorumu Çalıştır'}
                  </button>
                </div>

                <div className="panel" style={{ margin: 0, padding: 12 }}>
                  <h4 style={{ margin: '0 0 6px' }}>2. Sözleşme / PO ↔ Talep Çapraz Kontrol</h4>
                  <input type="file" accept=".docx,.txt" onChange={(e) => setSozFile(e.target.files?.[0] || null)} style={{ width: '100%', marginBottom: 6 }} />
                  <textarea
                    rows={2}
                    style={{ width: '100%', marginBottom: 8 }}
                    placeholder="Veya sözleşme/PO maddelerini buraya yapıştırın..."
                    value={sozMetin}
                    onChange={(e) => setSozMetin(e.target.value)}
                  />
                  <button className="btn primary" disabled={busy} onClick={calistirSozlesmeKiyas}>
                    ✦ Sözleşme ile Kıyasla
                  </button>
                </div>

                <div className="panel" style={{ margin: 0, padding: 12 }}>
                  <h4 style={{ margin: '0 0 6px' }}>3. Onay / Revize E-Posta Taslağı Üret</h4>
                  <select value={mailHedef} onChange={(e) => setMailHedef(e.target.value)} style={{ width: '100%', marginBottom: 6 }}>
                    <option value="talep_eden">Talep Sahibine (Eksik / Düzeltme Talebi)</option>
                    <option value="mip">ÜPM MIP Sorumlusuna (Hazır Edim Tarihi Onayı - Md. 9)</option>
                    <option value="pkd">TYM PKD Sorumlusuna (Sözleşme & Stok/BOM Kontrolü - Md. 5/7/8)</option>
                    <option value="gssym">GSSYM'ye (Geçmiş Yıl Sözleşme İmza Onayı - Md. 4)</option>
                  </select>
                  <input
                    style={{ width: '100%', marginBottom: 8 }}
                    placeholder="Maile eklenecek özel not (opsiyonel)..."
                    value={mailEkNot}
                    onChange={(e) => setMailEkNot(e.target.value)}
                  />
                  <button className="btn primary" disabled={busy} onClick={calistirMailTaslak}>
                    ✉ Mail Taslağı Hazırla
                  </button>
                </div>
              </div>

              {aiCikti && (
                <div style={{ padding: '0 14px 14px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                    <b>{aiBaslik}</b>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                      <div className="seg-group">
                        <button type="button" className={`seg-btn ${aiGorunum === 'zengin' ? 'active' : ''}`} onClick={() => setAiGorunum('zengin')}>
                          ✨ Zengin (Açık)
                        </button>
                        <button type="button" className={`seg-btn ${aiGorunum === 'koyu' ? 'active' : ''}`} onClick={() => setAiGorunum('koyu')}>
                          🌙 Zengin (Koyu)
                        </button>
                        <button type="button" className={`seg-btn ${aiGorunum === 'ham' ? 'active' : ''}`} onClick={() => setAiGorunum('ham')}>
                          {'{ }'} Ham Metin
                        </button>
                      </div>
                      <button
                        className="btn"
                        onClick={() => {
                          setIstisnaNotu((prev) => (prev ? `${prev}\n${aiCikti.slice(0, 500)}` : aiCikti.slice(0, 500)));
                          setSekme('kontrol');
                          toast.success('Yorum özeti İstisna / Kontrol Notu alanına aktarıldı.');
                        }}
                      >
                        ↳ Kontrol Notuna Aktar
                      </button>
                      <button className="btn" onClick={bicimliKopyala}>
                        📋 Biçimli Kopyala
                      </button>
                    </div>
                  </div>
                  {aiGorunum === 'ham' ? (
                    <div className="ai-box">{aiCikti}</div>
                  ) : (
                    <RichAiMarkdown text={aiCikti} dark={aiGorunum === 'koyu'} />
                  )}
                </div>
              )}

              {data.aiGecmis?.length > 0 && (
                <div style={{ padding: '0 14px 14px' }}>
                  <div style={{ fontWeight: 700, marginBottom: 6 }}>Kaydedilen Yorum Geçmişi ({data.aiGecmis.length})</div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {data.aiGecmis.map((g) => (
                      <button
                        key={g.id}
                        className="btn"
                        onClick={() => {
                          setAiBaslik(`${g.baslik} (${g.model_bilgisi || ''})`);
                          setAiCikti(g.sonuc_metni);
                        }}
                      >
                        {g.analiz_turu?.startsWith('llmsuite') ? '🤖 ' : '✦ '}
                        {g.baslik} · {fmtDate(g.olusturuldu)}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </>
        ) : (
          <>
            <div className="panel">
              <div className="panel-head">
                <h2>SAP GUI VA01 Başlık, Muhatap & Tarih Hazırlığı (Kaydetmeden Açık Bırakır)</h2>
                <span className="badge amber">Ctrl+S (Kaydet) ÇAĞRILMAZ</span>
              </div>

              {!kontrol.va01Acilabilir ? (
                <div style={{ padding: 18 }}>
                  <div className="rule-item Kirmizi">
                    <h4>VA01 Henüz Açılamaz</h4>
                    <p>
                      {kontrol.kirmiziSayisi > 0
                        ? `Bu talepte ${kontrol.kirmiziSayisi} adet Kırmızı (engelleyici) kural hatası var.`
                        : 'Turuncu/Sarı uyarılar mevcut. Lütfen "1. Kural Kontrolü & Onay" sekmesinden uyarıları inceleyip onay verin.'}
                    </p>
                  </div>
                </div>
              ) : (
                <form onSubmit={va01Baslat}>
                  <div style={{ padding: '12px 14px 0' }}>
                    <div className="rule-item" style={{ borderLeftColor: svBos ? '#e11d48' : '#0284c7', background: svBos ? '#fff1f2' : '#f0f9ff', marginBottom: 4 }}>
                      <h4>{svBos ? '⚠ Sipariş Veren Zorunludur!' : '✓ Önce Tüm Başlık Verileri → En Son Kalemler & Otomatik ATP Çözücü'}</h4>
                      <p>
                        <b>1) Önce Başlık + Eksiklik Günlüğü (Ctrl+F8):</b> Muhataplar, SAS, tarihler, ödeme koşulu, Incoterms girildikten hemen sonra <code>Düzenle → Eksiklik günlüğü (Ctrl+F8)</code> açılıp <b>Son Kullanıcı Müşt.</b>, <b>Aselsan sözleşme no</b>, <b>S.Ö. CRM Belge No</b>, <b>Fatura tipi</b>, <b>Orjinal sözleşme tutarı</b>, <b>Sözleşme başlangıcı / bitişi</b> ve <b>Szl.imza tarihi</b> <code>Verileri tamamla</code> ile doldurulur.{' '}
                        <b>2) En Son Kalemler:</b> Kalemler tek tek girilir ve <b>Kullanılabilirlik Kontrolü (ATP / SAPLATPC)</b> ekranları otomatik geçilir.
                      </p>
                    </div>
                  </div>

                  {/* Bölüm A: Zorunlu Muhatap, Sözleşme/CRM (Eksiklik Günlüğü) & Başlık Tarihleri */}
                  <div className="form-grid">
                    <label>
                      <span style={{ color: svBos ? '#be123c' : undefined }}>* Sipariş Veren (Müşteri Kodu veya Adı)</span>
                      <input
                        value={va01Form.siparisVeren}
                        onChange={(e) => {
                          const v = e.target.value;
                          setVa01Form((p) => ({
                            ...p,
                            siparisVeren: v,
                            maliTeslimAlan: !p.maliTeslimAlan || p.maliTeslimAlan === p.siparisVeren ? v : p.maliTeslimAlan,
                            sonKullanici: !p.sonKullanici || p.sonKullanici === p.siparisVeren ? v : p.sonKullanici,
                          }));
                        }}
                        style={svBos ? { borderColor: '#e11d48', background: '#fff1f2' } : undefined}
                        placeholder="Örn: 402502 veya KEMER MEDICAL CENTER"
                      />
                    </label>

                    <label>
                      <span style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span>* Malı Teslim Alan (Kod veya Ad)</span>
                        <a
                          href="#ayni"
                          onClick={(e) => { e.preventDefault(); setF('maliTeslimAlan', va01Form.siparisVeren); }}
                          style={{ fontSize: 11, color: '#4338ca' }}
                        >
                          Sipariş Veren ile Aynı Yap
                        </a>
                      </span>
                      <input
                        value={va01Form.maliTeslimAlan}
                        onChange={(e) => setF('maliTeslimAlan', e.target.value)}
                        placeholder="Boşsa Sipariş Veren ile aynı girilir"
                      />
                    </label>

                    <label>
                      <span style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span>Son Kullanıcı Müşt. (Eksiklik Günlüğü)</span>
                        <a
                          href="#ayni-sk"
                          onClick={(e) => { e.preventDefault(); setF('sonKullanici', va01Form.siparisVeren); }}
                          style={{ fontSize: 11, color: '#4338ca' }}
                        >
                          Sipariş Veren ile Aynı
                        </a>
                      </span>
                      <input
                        value={va01Form.sonKullanici}
                        onChange={(e) => setF('sonKullanici', e.target.value)}
                        placeholder="Kod veya Ad (Boşsa Sipariş Veren kodu kullanılır)"
                      />
                    </label>

                    <label>
                      Aselsan Sözleşme No & Fatura Tipi (Eksiklik Günlüğü)
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '68%' }} value={va01Form.aselsanSozlesmeNo} onChange={(e) => setF('aselsanSozlesmeNo', e.target.value)} placeholder="SS / SOZ-..." />
                        <input style={{ width: '32%' }} value={va01Form.faturaTipi} onChange={(e) => setF('faturaTipi', e.target.value)} placeholder="M / D" />
                      </div>
                    </label>

                    <label>
                      S.Ö. CRM Belge No & Orjinal Sözleşme Tutarı
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '58%' }} value={va01Form.crmTeklifNo} onChange={(e) => setF('crmTeklifNo', e.target.value)} placeholder="QUO-... / CAAAAA" />
                        <input style={{ width: '42%' }} value={va01Form.orijinalSozlesmeTutari} onChange={(e) => setF('orijinalSozlesmeTutari', e.target.value)} placeholder="Orj. Tutar" />
                      </div>
                    </label>

                    <label>
                      Szl. İmza Tarihi (Eksiklik Günlüğü - gg.aa.yyyy)
                      <input value={va01Form.sozlesmeImzaTarihi} onChange={(e) => setF('sozlesmeImzaTarihi', e.target.value)} placeholder="Örn: 10.11.2026" />
                    </label>

                    <label>
                      SAS Numarası (VBKD-BSTKD)
                      <input value={va01Form.sasNo} onChange={(e) => setF('sasNo', e.target.value)} placeholder="Örn: 4600019061" />
                    </label>

                    <label>
                      SAS Tarihi (gg.aa.yyyy)
                      <input value={va01Form.sasTarihi} onChange={(e) => setF('sasTarihi', e.target.value)} placeholder="Örn: 16.11.2026" />
                    </label>

                    <label>
                      İstenen Teslim Tarihi (gg.aa.yyyy)
                      <input value={va01Form.istenenTeslimTarihi} onChange={(e) => setF('istenenTeslimTarihi', e.target.value)} placeholder="Örn: 30.11.2026" />
                    </label>

                    <label>
                      Sözleşme Başlangıç / Bitiş (gg.aa.yyyy)
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '50%' }} value={va01Form.sozlesmeBaslangic} onChange={(e) => setF('sozlesmeBaslangic', e.target.value)} placeholder="Başlangıç" />
                        <input style={{ width: '50%' }} value={va01Form.sozlesmeBitis} onChange={(e) => setF('sozlesmeBitis', e.target.value)} placeholder="Bitiş" />
                      </div>
                    </label>

                    <label>
                      Belge Para Birimi & Ödeme Koşulu
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '38%' }} value={va01Form.paraBirimi} onChange={(e) => setF('paraBirimi', e.target.value)} placeholder="USD" />
                        <input style={{ width: '62%' }} value={va01Form.odemeKosulu} onChange={(e) => setF('odemeKosulu', e.target.value)} placeholder="Örn: 0030 / 0000" />
                      </div>
                    </label>

                    <label>
                      Incoterms (Kod + Yer)
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '35%' }} value={va01Form.inco1} onChange={(e) => setF('inco1', e.target.value)} placeholder="DAP" />
                        <input style={{ width: '65%' }} value={va01Form.inco2} onChange={(e) => setF('inco2', e.target.value)} placeholder="ASELSAN / ANKARA" />
                      </div>
                    </label>

                    <label>
                      Satış Org. / Dağıtım Knl. / Bölüm
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '38%' }} value={va01Form.satisOrg} onChange={(e) => setF('satisOrg', e.target.value)} placeholder="9990" />
                        <input style={{ width: '31%' }} value={va01Form.dagitimKanali} onChange={(e) => setF('dagitimKanali', e.target.value)} placeholder="10" />
                        <input style={{ width: '31%' }} value={va01Form.bolum} onChange={(e) => setF('bolum', e.target.value)} placeholder="10" />
                      </div>
                    </label>

                    <label>
                      Üretim Yeri & Sipariş Nedeni (AUGRU)
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input style={{ width: '52%' }} value={va01Form.uretimYeri} onChange={(e) => setF('uretimYeri', e.target.value)} placeholder="Ür.Yeri (Otomatik)" />
                        <input style={{ width: '48%' }} value={va01Form.siparisNedeni} onChange={(e) => setF('siparisNedeni', e.target.value)} placeholder="Sip.Nedeni (Ops.)" />
                      </div>
                    </label>

                    <label style={{ justifyContent: 'center' }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 14 }}>
                        <input type="checkbox" checked={reuseOpenSession} onChange={(e) => setReuseOpenSession(e.target.checked)} />
                        Açık SAP GUI oturumu varsa şifresiz kullan
                      </span>
                    </label>

                    <label style={{ justifyContent: 'center' }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 14 }}>
                        <input type="checkbox" checked={va01Form.zorlaKalemTipi} onChange={(e) => setF('zorlaKalemTipi', e.target.checked)} />
                        Kalem tipini (KlmT) rapordan zorla
                      </span>
                    </label>

                    <label style={{ justifyContent: 'center' }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 8, fontWeight: 600, color: '#0f172a' }}>
                        <input type="checkbox" checked={checkIncompletionLog} onChange={(e) => setCheckIncompletionLog(e.target.checked)} />
                        📋 SAP Eksiklik Günlüğünü (Ctrl+F8) kontrol et & tamamla
                      </span>
                    </label>

                    <label style={{ justifyContent: 'center' }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 8, fontWeight: 600, color: '#4338ca' }}>
                        <input type="checkbox" checked={otoAiDuzelt} onChange={(e) => setOtoAiDuzelt(e.target.checked)} />
                        🤖 Hata/eksiklikte 2. LLM Flow ile betiği onar & tekrar dene
                      </span>
                    </label>

                    {!reuseOpenSession && (
                      <>
                        <label>
                          SAP Kullanıcı Adı ({health?.sapBaglanti || 'KKP CANLI'})
                          <input value={sapUser} onChange={(e) => setSapUser(e.target.value)} autoComplete="off" placeholder="SAP kullanıcınız" />
                        </label>
                        <label>
                          SAP Şifresi (Diske/DB'ye yazılmaz!)
                          <input type="password" value={sapPassword} onChange={(e) => setSapPassword(e.target.value)} autoComplete="new-password" placeholder="••••••••" />
                        </label>
                      </>
                    )}
                  </div>

                  <div style={{ padding: '0 14px 12px', display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                    <button type="submit" className="btn sap" disabled={busy}>
                      {busy ? 'SAP GUI & Eksiklik Günlüğü İşleniyor...' : '🚀 SAP VA01 Aç, Eksiklik Günlüğünü Tamamla (Kaydetme!)'}
                    </button>
                    <button type="button" className="btn" disabled={busy} onClick={va01AlanlariniKaydet}>
                      💾 Bu Alan Bilgilerini Kaydet
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={vbsIndir}
                      title="Uzak sunucudan çalışıyorsanız kendi bilgisayarınızdaki açık SAP oturumunda çift tıklayarak çalıştırabilirsiniz"
                    >
                      ⬇ Şifresiz VA01 .vbs Scripti İndir (VDI / Uzak PC)
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={() => (betikAcik ? setBetikAcik(false) : betikBilgisiYukle(true))}
                    >
                      📜 {betikAcik ? 'Python Betiğini Gizle' : 'Aktif Python Betiği (va01_fill.py)'}
                    </button>
                  </div>

                  {/* 2. LLM Suite Flow — Manuel Betik Düzeltme & Yeniden Deneme Çubuğu */}
                  <div style={{ margin: '0 14px 14px', padding: 12, borderRadius: 8, background: '#eef2ff', border: '1px solid #c7d2fe' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                      <div>
                        <b style={{ color: '#312e81', fontSize: 13 }}>
                          🤖 2. ASELSAN LLM Suite Kod Düzeltme Akışı (MCP +1 Port: :{health?.va01McpPort || (health?.mcpPort || 5101) + 1})
                        </b>
                        <div className="muted" style={{ fontSize: 11.5, color: '#4338ca' }}>
                          Son VA01 popuplarını, sistem mesajlarını ve Eksiklik Günlüğünü 2. Flow'a iletir; tam güncellenmiş Python betiğini alıp <b>Kayıt Yasağı</b> doğrulamasından geçirir.
                        </div>
                      </div>
                      <span className={`badge ${health?.va01FlowHazir ? 'purple' : 'amber'}`}>
                        {health?.va01FlowHazir ? '✓ 2. Kod Flow Hazır' : '⚠ 2. Flow ID / Key Ayarlayın'}
                      </span>
                    </div>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                      <input
                        style={{ flex: '1 1 280px', background: '#fff' }}
                        placeholder="Opsiyonel düzeltme notu (örn: 'Sipariş nedenini 001 seç', 'Fiyatlandırma popupında Enter bas')..."
                        value={aiOnarTalimat}
                        onChange={(e) => setAiOnarTalimat(e.target.value)}
                      />
                      <button type="button" className="btn" disabled={busy} onClick={() => va01AiOnarCalistir(false)}>
                        🔧 Sadece Betiği Onar
                      </button>
                      <button type="button" className="btn primary" disabled={busy} onClick={() => va01AiOnarCalistir(true)}>
                        🔧+🚀 Betiği Onar & VA01'de Tekrar Dene
                      </button>
                      {!health?.va01FlowHazir && (
                        <button type="button" className="btn" onClick={onOpenSettings}>
                          ⚙ 2. Flow Ayarla
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Aktif Python Betiği Görüntüleyici & Fabrika Sıfırlama */}
                  {betikAcik && betikBilgi && (
                    <div style={{ margin: '0 14px 14px', padding: 12, borderRadius: 8, background: '#0f172a', color: '#e2e8f0' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                        <div style={{ fontSize: 12 }}>
                          <b>{betikBilgi.aktifYol}</b> · {betikBilgi.satirSayisi} satır ·{' '}
                          <span className={`badge ${betikBilgi.orijinalIleAyniMi ? 'green' : 'purple'}`}>
                            {betikBilgi.orijinalIleAyniMi ? 'Fabrika Orijinal Sürüm' : 'AI Tarafından Güncellenmiş Sürüm'}
                          </span>
                          {betikBilgi.yedekler?.length > 0 && (
                            <span style={{ marginLeft: 8, color: '#94a3b8' }}>({betikBilgi.yedekler.length} yedek mevcut)</span>
                          )}
                        </div>
                        <div style={{ display: 'flex', gap: 6 }}>
                          {!betikBilgi.orijinalIleAyniMi && betikBilgi.fabrikaYedegiMevcut && (
                            <button type="button" className="btn" disabled={busy} onClick={betigiFabrikayaSifirla}>
                              ↺ Fabrika Orijinal Betiğine Dön
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn"
                            onClick={() => {
                              navigator.clipboard.writeText(betikBilgi.kod || '');
                              toast.success('va01_fill.py panoya kopyalandı.');
                            }}
                          >
                            📋 Kodu Kopyala
                          </button>
                        </div>
                      </div>
                      <pre style={{ margin: 0, maxHeight: 260, overflow: 'auto', fontSize: 11.5, fontFamily: 'Consolas, monospace', whiteSpace: 'pre' }}>
                        {betikBilgi.kod}
                      </pre>
                    </div>
                  )}

                  {/* Zengin VA01 Telemetri Raporu (Popuplar + Sbar + Eksiklik Günlüğü + Deneme Geçmişi) */}
                  <Va01TelemetriRaporu sonuc={va01Sonuc} />

                  {/* Kaydedilmiş VA01 Çalışma Geçmişi */}
                  {data.va01Gecmis?.length > 0 && (
                    <div style={{ padding: '0 14px 14px' }}>
                      <div style={{ fontWeight: 700, marginBottom: 6, fontSize: 12.5 }}>
                        🕘 Bu Sürecin VA01 Deneme & Telemetri Geçmişi ({data.va01Gecmis.length}) — İncelemek için tıklayın:
                      </div>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {data.va01Gecmis.map((g) => (
                          <button
                            key={g.id}
                            type="button"
                            className="btn"
                            onClick={() => setVa01Sonuc(g)}
                          >
                            {g.basarili ? '✓ ' : '✕ '}
                            Deneme #{g.deneme_no} {g.ai_duzeltme_yapildi ? '🤖 ' : ''}
                            {g.hata_kodu ? `(${g.hata_kodu}) ` : ''}· {fmtDate(g.olusturuldu)}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </form>
              )}
            </div>

            {/* VA01'e Yazılacak Kalem Tablosu Önizlemesi */}
            <div className="panel">
              <div className="panel-head">
                <h2>VA01 Kalem Tablosuna Yazılacak Veriler ({kalemler.length} Kalem)</h2>
                <span className="muted">Önce Malzeme/Miktar/1.Tarih doğrulanır, ardından Tutar (Birim Fiyat), PB ve PYP Öğesi yazılır.</span>
              </div>
              <div className="table-wrap" style={{ maxHeight: '32vh' }}>
                <table>
                  <thead>
                    <tr>
                      <th>Kalem</th><th>Malzeme</th><th className="num">Sipariş Miktarı</th><th>ÖB</th>
                      <th className="num">Tutar (Birim Fiyat)</th><th>PB</th><th>KlmT</th><th>ÜDKlm</th>
                      <th>1.Tarih (Teslim)</th><th>Hazır Edim</th><th>PYP Öğesi</th>
                    </tr>
                  </thead>
                  <tbody>
                    {kalemler.map((k) => (
                      <tr key={k.id}>
                        <td>{k.kalem_no}</td>
                        <td><b>{k.malzeme_no}</b></td>
                        <td className="num">{k.miktar_ham || fmtNum(k.miktar, 3)}</td>
                        <td>{k.olcu_birimi}</td>
                        <td className="num"><b>{k.birim_fiyat_ham || fmtNum(k.birim_fiyat)}</b></td>
                        <td>{k.para_birimi || va01Form.paraBirimi}</td>
                        <td>{(k.kalem_tipi || '').trim() || '-'}</td>
                        <td>{k.ust_kalem || '-'}</td>
                        <td>{fmtDate(k.teslim_tarihi)}</td>
                        <td>{fmtDate(k.hazir_edim_tarihi)}</td>
                        <td><code>{k.pyp_ogesi || '-'}</code></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

const KANBAN_KOLONLARI = [
  { key: 'ENGEL', icon: '🔴', baslik: 'Engel Var', aciklama: 'Eksik/hatalı zorunlu alan' },
  { key: 'UYARI', icon: '🟠', baslik: 'İnceleme & Onay Bekleyen', aciklama: 'Uyarı incelemesi bekliyor' },
  { key: 'ONAYLI', icon: '🔵', baslik: 'Onaylandı (VA01 Hazır)', aciklama: 'İstisna/kontrol onayı verildi' },
  { key: 'HAZIR', icon: '🟢', baslik: 'Kusursuz Hazır', aciklama: 'Doğrudan SAP VA01 açılabilir' },
];

function basHarfler(ad) {
  if (!ad) return '?';
  const parcalar = String(ad).trim().split(/\s+/).filter(Boolean);
  if (parcalar.length === 1) return parcalar[0].slice(0, 2).toUpperCase();
  return (parcalar[0][0] + parcalar[parcalar.length - 1][0]).toUpperCase();
}

function KanbanPanosu({ rows, kanbanGrup, onSelect }) {
  const [kolonLimit, setKolonLimit] = useState({});

  const kolonlar = useMemo(() => {
    if (kanbanGrup === 'akis') {
      const harita = new Map();
      for (const r of rows) {
        const k = r.akis_durumu || '(Akış Durumu Boş)';
        if (!harita.has(k)) harita.set(k, []);
        harita.get(k).push(r);
      }
      return Array.from(harita.entries()).map(([k, list]) => ({
        key: k,
        cls: '',
        icon: '📌',
        baslik: k,
        aciklama: 'İş akışı adımı',
        items: list,
      }));
    }
    return KANBAN_KOLONLARI.map((c) => ({
      ...c,
      cls: c.key,
      items: rows.filter((r) => r.kontrol_durumu === c.key),
    }));
  }, [rows, kanbanGrup]);

  return (
    <div
      className="kanban-board"
      style={
        kanbanGrup === 'akis'
          ? { gridTemplateColumns: `repeat(${Math.max(1, kolonlar.length)}, minmax(300px, 1fr))` }
          : undefined
      }
    >
      {kolonlar.map((col) => {
        const gosterilen = kolonLimit[col.key] || 35;
        const dilim = col.items.slice(0, gosterilen);
        const kalan = col.items.length - dilim.length;
        return (
          <div key={col.key} className={`kanban-col ${col.cls}`}>
            <div className="kanban-col-head">
              <div>
                <div className="kanban-col-title">
                  <span>{col.icon}</span>
                  <span>{col.baslik}</span>
                </div>
                <div className="muted" style={{ fontSize: 11 }}>{col.aciklama}</div>
              </div>
              <span className="kanban-count">{col.items.length}</span>
            </div>

            <div className="kanban-col-body">
              {dilim.length === 0 ? (
                <div className="empty" style={{ padding: 18, fontSize: 12 }}>Bu sütunda talep yok</div>
              ) : (
                dilim.map((r) => (
                  <div
                    key={r.surec_no}
                    className={`kanban-card ${r.kontrol_durumu || ''}`}
                    onClick={() => onSelect(r.surec_no)}
                  >
                    <div className="kc-top">
                      <span className="kc-surec">#{r.surec_no}</span>
                      <div style={{ display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap' }}>
                        {r.siparis_turu && <span className="badge gray">{r.siparis_turu}</span>}
                        {r.ai_yorum_sayisi > 0 && (
                          <span className="badge purple" title="Kaydedilmiş AI / LLM Suite yorumu mevcut">
                            🤖 {r.ai_yorum_sayisi}
                          </span>
                        )}
                        {r.va01_acildi_mi ? (
                          <span className="badge green">✓ VA01 {r.girilen_sd_no || 'Açıldı'}</span>
                        ) : r.va01_acilabilir ? (
                          <span className="badge blue">VA01 Hazır</span>
                        ) : null}
                      </div>
                    </div>

                    <div className="kc-customer" title={r.siparis_veren || ''}>
                      {r.siparis_veren || <span className="muted" style={{ fontWeight: 500 }}>Sipariş Veren Belirtilmemiş</span>}
                    </div>

                    {(r.sozlesme_adi || r.belge_no) && (
                      <div className="kc-sub" title={r.sozlesme_adi || r.belge_no}>
                        {r.belge_no ? `${r.belge_no}` : ''}{r.sozlesme_adi ? ` · ${r.sozlesme_adi}` : ''}
                      </div>
                    )}

                    <div className="kc-chips">
                      {r.crm_teklif_no ? (
                        <span className="kc-chip" title="CRM Teklif No">CRM: {r.crm_teklif_no}</span>
                      ) : (
                        <span className="kc-chip missing">CRM Boş</span>
                      )}
                      {r.aselsan_sozlesme_no && r.aselsan_sozlesme_no !== 'SS' && (
                        <span className="kc-chip" title="ASELSAN Sözleşme No">Söz: {r.aselsan_sozlesme_no}</span>
                      )}
                      <span className={`kc-chip ${!r.kalem_sayisi ? 'missing' : ''}`}>
                        📦 {r.kalem_sayisi || 0} kalem
                      </span>
                    </div>

                    {r.onecikan_bulgu && (
                      <div className="kc-issue" title={r.onecikan_bulgu}>
                        {r.kirmizi_sayisi > 0 ? '🔴 ' : r.turuncu_sayisi > 0 ? '🟠 ' : '🟡 '}
                        {r.onecikan_bulgu}
                      </div>
                    )}

                    <div className="kc-foot">
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                        <span className="kc-avatar">{basHarfler(r.talep_eden)}</span>
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={r.talep_eden_departman || ''}>
                          {r.talep_eden || '-'}
                        </span>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexShrink: 0 }}>
                        {(r.kirmizi_sayisi > 0 || r.turuncu_sayisi > 0 || r.sari_sayisi > 0) && (
                          <span style={{ fontSize: 10.5, fontWeight: 700 }}>
                            {r.kirmizi_sayisi > 0 ? `🔴${r.kirmizi_sayisi} ` : ''}
                            {r.turuncu_sayisi > 0 ? `🟠${r.turuncu_sayisi} ` : ''}
                            {r.sari_sayisi > 0 ? `🟡${r.sari_sayisi}` : ''}
                          </span>
                        )}
                        {r.kalem_toplam_tutar != null && (
                          <span className="kc-amount">
                            {fmtNum(r.kalem_toplam_tutar, 0)} {r.para_birimi || ''}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                ))
              )}

              {kalan > 0 && (
                <button
                  className="btn"
                  style={{ justifyContent: 'center', width: '100%' }}
                  onClick={() => setKolonLimit((p) => ({ ...p, [col.key]: gosterilen + 40 }))}
                >
                  Daha Fazla Göster (+{kalan})
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export default function App() {
  const [health, setHealth] = useState(null);
  const [ozet, setOzet] = useState(null);
  const [sayilar, setSayilar] = useState({ engel: 0, uyari: 0, onayli: 0, hazir: 0, toplam: 0 });
  const [rows, setRows] = useState([]);
  const [ara, setAra] = useState('');
  const [durum, setDurum] = useState('');
  const [kontrolDurumu, setKontrolDurumu] = useState('');
  const [gorunum, setGorunum] = useState('kanban'); // 'kanban' | 'tablo'
  const [kanbanGrup, setKanbanGrup] = useState('kontrol'); // 'kontrol' | 'akis'
  const [busy, setBusy] = useState(false);
  const [uyarilar, setUyarilar] = useState([]);
  const [secili, setSecili] = useState(null);
  const [ayarAcik, setAyarAcik] = useState(false);
  const fileRef = useRef(null);

  const yukle = useCallback(async () => {
    try {
      const [h, o, t] = await Promise.all([
        api.health(),
        api.ozet(),
        api.talepler({ ara, durum, kontrolDurumu }),
      ]);
      setHealth(h);
      setOzet(o);
      setSayilar(t.sayilar || { engel: 0, uyari: 0, onayli: 0, hazir: 0, toplam: 0 });
      setRows(t.kayitlar || []);
    } catch (e) {
      toast.error(`API'ye ulaşılamadı: ${e.message}`);
    }
  }, [ara, durum, kontrolDurumu]);

  useEffect(() => {
    const id = setTimeout(yukle, 220);
    return () => clearTimeout(id);
  }, [yukle]);

  const sonucuIsle = (r) => {
    toast.success(`${r.talepSayisi} talep, ${r.kalemSayisi} kalem içe aktarıldı.`);
    setUyarilar(r.uyarilar || []);
    yukle();
  };

  const klasordenAktar = async () => {
    setBusy(true);
    try { sonucuIsle(await api.importKlasor()); }
    catch (e) { toast.error(e.message); }
    finally { setBusy(false); }
  };

  const dosyaYukle = async (e) => {
    if (!e.target.files?.length) return;
    setBusy(true);
    try { sonucuIsle(await api.importYukle(e.target.files)); }
    catch (err) { toast.error(err.message); }
    finally { setBusy(false); e.target.value = ''; }
  };

  return (
    <div className="layout">
      <div className="topbar">
        <div>
          <h1>UGES SD Giriş Kontrol & SAP VA01 Hazırlık Merkezi</h1>
          <small>
            DB: <b>{health?.dbHost || '...'} / {health?.veritabani || '...'}</b> (şema: <b>{health?.sema || 'sd'}</b>) ·
            Python: {health?.pythonMevcut ? '✓ Hazır' : '⚠ Kontrol Edin'} ·
            SAP GUI: {health?.sapGuiMevcut ? `✓ ${health.sapBaglanti}` : '⚠ Yok (.vbs modu aktif)'} ·
            MCP-1: <b>✓ :{health?.mcpPort || 5101}</b> ·
            MCP-2 (VA01 +1): <b>✓ :{health?.va01McpPort || (health?.mcpPort || 5101) + 1}</b> ·
            Flow-1: {health?.llmSuiteHazir ? '✓' : '⚠'} ·
            Flow-2 (VA01 Kod): {health?.va01FlowHazir ? '✓' : '⚠'}
          </small>
        </div>
        <div className="toolbar">
          <button className="btn light" onClick={() => setAyarAcik(true)}>
            ⚙ Çift Flow & MCP (:{health?.mcpPort || 5101} / :{health?.va01McpPort || (health?.mcpPort || 5101) + 1})
          </button>
          <button className="btn light" disabled={busy} onClick={klasordenAktar} title={health?.veriKlasoru}>
            {busy ? 'Aktarılıyor...' : '↻ SD Klasöründen İçe Aktar'}
          </button>
          <button className="btn light" disabled={busy} onClick={() => fileRef.current?.click()}>
            ⬆ Excel Yükle
          </button>
          <input ref={fileRef} type="file" accept=".xlsx" multiple hidden onChange={dosyaYukle} />
        </div>
      </div>

      <div className="cards">
        <div className={`card ${kontrolDurumu === '' ? 'active' : ''}`} onClick={() => setKontrolDurumu('')}>
          <div className="label">Toplam Talep / Kalem</div>
          <div className="value">{fmtNum(sayilar.toplam, 0)} <small className="muted" style={{ fontSize: 13 }}>/ {fmtNum(ozet?.genel?.kalem_sayisi, 0)} kalem</small></div>
        </div>
        <div className={`card ${kontrolDurumu === 'ENGEL' ? 'active' : ''}`} onClick={() => setKontrolDurumu(kontrolDurumu === 'ENGEL' ? '' : 'ENGEL')}>
          <div className="label" style={{ color: '#be123c' }}>🔴 Kırmızı (Engel Var)</div>
          <div className="value" style={{ color: '#be123c' }}>{fmtNum(sayilar.engel, 0)}</div>
        </div>
        <div className={`card ${kontrolDurumu === 'UYARI' ? 'active' : ''}`} onClick={() => setKontrolDurumu(kontrolDurumu === 'UYARI' ? '' : 'UYARI')}>
          <div className="label" style={{ color: '#c2410c' }}>🟠/🟡 Uyarı (İnceleme Bekleyen)</div>
          <div className="value" style={{ color: '#c2410c' }}>{fmtNum(sayilar.uyari, 0)}</div>
        </div>
        <div className={`card ${kontrolDurumu === 'ONAYLI' ? 'active' : ''}`} onClick={() => setKontrolDurumu(kontrolDurumu === 'ONAYLI' ? '' : 'ONAYLI')}>
          <div className="label" style={{ color: '#1d4ed8' }}>✓ Onaylanan (VA01 Hazır)</div>
          <div className="value" style={{ color: '#1d4ed8' }}>{fmtNum(sayilar.onayli, 0)}</div>
        </div>
        <div className={`card ${kontrolDurumu === 'HAZIR' ? 'active' : ''}`} onClick={() => setKontrolDurumu(kontrolDurumu === 'HAZIR' ? '' : 'HAZIR')}>
          <div className="label" style={{ color: '#047857' }}>🟢 Kusursuz Hazır</div>
          <div className="value" style={{ color: '#047857' }}>{fmtNum(sayilar.hazir, 0)}</div>
        </div>
      </div>

      {uyarilar.length > 0 && (
        <div className="panel">
          <div className="panel-head">
            <h2>İçe Aktarma Notları</h2>
            <button className="btn" onClick={() => setUyarilar([])}>Gizle</button>
          </div>
          <ul className="warn-list">{uyarilar.map((u, i) => <li key={i}>{u}</li>)}</ul>
        </div>
      )}

      <div className="panel">
        <div className="panel-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h2>SD Talepleri ({rows.length})</h2>
            <div className="seg-group">
              <button
                type="button"
                className={`seg-btn ${gorunum === 'kanban' ? 'active' : ''}`}
                onClick={() => setGorunum('kanban')}
              >
                ▦ Kanban Kartları
              </button>
              <button
                type="button"
                className={`seg-btn ${gorunum === 'tablo' ? 'active' : ''}`}
                onClick={() => setGorunum('tablo')}
              >
                ☰ Liste Tablosu
              </button>
            </div>
            {gorunum === 'kanban' && (
              <div className="seg-group">
                <button
                  type="button"
                  className={`seg-btn ${kanbanGrup === 'kontrol' ? 'active' : ''}`}
                  onClick={() => setKanbanGrup('kontrol')}
                >
                  Kontrol Durumuna Göre
                </button>
                <button
                  type="button"
                  className={`seg-btn ${kanbanGrup === 'akis' ? 'active' : ''}`}
                  onClick={() => setKanbanGrup('akis')}
                >
                  Akış Durumuna Göre
                </button>
              </div>
            )}
          </div>
          <div className="toolbar">
            <input
              placeholder="Süreç / Müşteri / Sözleşme / Belge / CRM / Malzeme / Kişi ara..."
              value={ara}
              onChange={(e) => setAra(e.target.value)}
              style={{ width: 340 }}
            />
            <select value={kontrolDurumu} onChange={(e) => setKontrolDurumu(e.target.value)}>
              <option value="">Tüm Kontrol Durumları</option>
              <option value="ENGEL">🔴 Engel Var ({sayilar.engel})</option>
              <option value="UYARI">🟠 Uyarı Bekleyen ({sayilar.uyari})</option>
              <option value="ONAYLI">✓ Onaylandı ({sayilar.onayli})</option>
              <option value="HAZIR">🟢 Kusursuz Hazır ({sayilar.hazir})</option>
            </select>
            <select value={durum} onChange={(e) => setDurum(e.target.value)}>
              <option value="">Tüm Akış Durumları</option>
              {(ozet?.akis || []).map((a) => (
                <option key={a.ad} value={a.ad === '(boş)' ? '' : a.ad}>{a.ad} ({a.adet})</option>
              ))}
            </select>
          </div>
        </div>

        {gorunum === 'kanban' ? (
          <KanbanPanosu rows={rows} kanbanGrup={kanbanGrup} onSelect={(sno) => setSecili(sno)} />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Kontrol Durumu</th><th>Bulgular</th><th>Süreç No</th><th>Sipariş Veren</th><th>Belge No</th><th>Tür</th>
                  <th>CRM Teklif</th><th>ASELSAN Söz.</th><th>Talep Eden</th><th className="num">Kalem</th>
                  <th className="num">Kalem Toplamı</th><th className="num">Sözleşme Tutarı</th><th>Akış Durumu</th><th>VA01</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const et = KONTROL_ETIKET[r.kontrol_durumu] || { cls: 'gray', text: r.kontrol_durumu };
                  return (
                    <tr key={r.surec_no} className="clickable" onClick={() => setSecili(r.surec_no)}>
                      <td><span className={`badge ${et.cls}`}>{et.text}</span></td>
                      <td>
                        {r.kirmizi_sayisi > 0 && <span className="badge red" style={{ marginRight: 4 }}>🔴 {r.kirmizi_sayisi}</span>}
                        {r.turuncu_sayisi > 0 && <span className="badge orange" style={{ marginRight: 4 }}>🟠 {r.turuncu_sayisi}</span>}
                        {r.sari_sayisi > 0 && <span className="badge amber">🟡 {r.sari_sayisi}</span>}
                        {r.ai_yorum_sayisi > 0 && <span className="badge purple" style={{ marginLeft: 4 }}>🤖 {r.ai_yorum_sayisi}</span>}
                      </td>
                      <td><b>{r.surec_no}</b></td>
                      <td style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.siparis_veren || '-'}</td>
                      <td>{r.belge_no}</td>
                      <td>{r.siparis_turu || '-'}</td>
                      <td>{r.crm_teklif_no || <span className="badge red">BOŞ</span>}</td>
                      <td>{r.aselsan_sozlesme_no || '-'}</td>
                      <td title={r.talep_eden_departman}>{r.talep_eden || '-'}</td>
                      <td className="num">{r.kalem_sayisi || <span className="badge red">0</span>}</td>
                      <td className="num">{r.kalem_toplam_tutar != null ? `${fmtNum(r.kalem_toplam_tutar)} ${r.para_birimi || ''}` : '-'}</td>
                      <td className="num">{fmtNum(r.orijinal_sozlesme_tutari)}</td>
                      <td>{r.akis_durumu || '-'}</td>
                      <td>
                        {r.va01_acildi_mi ? (
                          <span className="badge green">Açıldı {r.girilen_sd_no ? `(${r.girilen_sd_no})` : ''}</span>
                        ) : r.va01_acilabilir ? (
                          <span className="badge blue">Hazır</span>
                        ) : (
                          <span className="muted">-</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {rows.length === 0 && (
                  <tr><td colSpan={14} className="empty">Seçilen filtreye uygun talep bulunamadı.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {secili && (
        <TalepDetay
          surecNo={secili}
          health={health}
          onClose={() => setSecili(null)}
          onRefresh={yukle}
          onOpenSettings={() => setAyarAcik(true)}
        />
      )}
      {ayarAcik && <LlmSuiteMcpModal onClose={() => setAyarAcik(false)} onSaved={yukle} />}
    </div>
  );
}
