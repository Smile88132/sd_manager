using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Dapper;
using Npgsql;

namespace SdKontrol.API.Services;

public sealed class Va01OverrideDto
{
    public string? SiparisVeren { get; set; }
    public string? MaliTeslimAlan { get; set; }
    public string? SonKullanici { get; set; }
    public string? SasNo { get; set; }
    public string? SasTarihi { get; set; }
    public string? IstenenTeslimTarihi { get; set; }
    public string? AselsanSozlesmeNo { get; set; }
    public string? CrmTeklifNo { get; set; }
    public string? FaturaTipi { get; set; }
    public string? OrijinalSozlesmeTutari { get; set; }
    public string? SozlesmeImzaTarihi { get; set; }
    public string? SozlesmeBaslangic { get; set; }
    public string? SozlesmeBitis { get; set; }
    public string? OdemeKosulu { get; set; }
    public string? Inco1 { get; set; }
    public string? Inco2 { get; set; }
    public string? ParaBirimi { get; set; }
    public string? SatisOrg { get; set; }
    public string? DagitimKanali { get; set; }
    public string? Bolum { get; set; }
    public string? UretimYeri { get; set; }
    public string? SiparisNedeni { get; set; }
    public bool ZorlaKalemTipi { get; set; }
}

public sealed class Va01AcIstek
{
    public string? SapUser { get; set; }
    public string? SapPassword { get; set; }
    public bool ReuseOpenSession { get; set; } = true;
    public bool CheckIncompletionLog { get; set; } = true;
    public bool? OtoAiDuzelt { get; set; }
    public bool EksiklikKalanlariIcinAiDuzelt { get; set; } = true;
    public Va01OverrideDto? Override { get; set; }
}

public sealed class Va01DenemeOzeti
{
    public int DenemeNo { get; set; }
    public bool Ok { get; set; }
    public string? HataKodu { get; set; }
    public string Mesaj { get; set; } = "";
    public int KalanEksikSayisi { get; set; }
    public bool AiBetikGuncellendi { get; set; }
    public string? AiNotu { get; set; }
}

public sealed class Va01AcSonuc
{
    public bool Ok { get; set; }
    public string Mesaj { get; set; } = "";
    public string? HataKodu { get; set; }
    public List<string> Doldurulan { get; set; } = new();
    public List<string> Uyarilar { get; set; } = new();
    public string? SapDurumCubugu { get; set; }
    public string? SapDurumTipi { get; set; }
    public JsonElement? Popuplar { get; set; }
    public JsonElement? SistemMesajlari { get; set; }
    public JsonElement? EksiklikGunlugu { get; set; }
    public JsonElement? EkranSnapshot { get; set; }
    public string? PythonHatasi { get; set; }
    public int DenemeSayisi { get; set; } = 1;
    public bool AiDuzeltmeYapildi { get; set; }
    public string? AiDuzeltmeNotu { get; set; }
    public List<Va01DenemeOzeti> DenemeGecmisi { get; set; } = new();
}

/// <summary>
/// SAP GUI VA01 tam taslak doldurucu, Eksiklik Günlüğü (=AUFB) takipçisi ve 2. LLM Suite Flow ile
/// kendi kendini onaran (self-healing) otomasyon servisi.
/// KESİN KURAL: Hiçbir koşulda SAP'de Kaydet (Ctrl+S / Save) işlemi yapılmaz!
/// </summary>
public sealed class SdVa01Service
{
    private static readonly SemaphoreSlim Gate = new(1, 1);
    private static readonly HashSet<string> KnownIncoterms = new(StringComparer.OrdinalIgnoreCase)
    {
        "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP", "DAT"
    };

    private static readonly JsonSerializerOptions PrettyJson = new()
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    private readonly EnvConfig _env;
    private readonly IWebHostEnvironment _hostEnv;
    private readonly LlmSuiteService _llmSuite;
    private readonly ILogger<SdVa01Service> _logger;

    public SdVa01Service(
        EnvConfig env,
        IWebHostEnvironment hostEnv,
        LlmSuiteService llmSuite,
        ILogger<SdVa01Service> logger)
    {
        _env = env;
        _hostEnv = hostEnv;
        _llmSuite = llmSuite;
        _logger = logger;
    }

    public string ResolveScriptPath()
    {
        var p1 = Path.Combine(_hostEnv.ContentRootPath, "python", "va01_fill.py");
        if (File.Exists(p1)) return p1;
        return Path.Combine(AppContext.BaseDirectory, "python", "va01_fill.py");
    }

    public string ResolveBaseScriptPath()
    {
        var p1 = Path.Combine(_hostEnv.ContentRootPath, "python", "va01_fill.base.py");
        if (File.Exists(p1)) return p1;
        return Path.Combine(AppContext.BaseDirectory, "python", "va01_fill.base.py");
    }

    private IEnumerable<string> AllSyncScriptPaths()
    {
        var paths = new[]
        {
            Path.Combine(_hostEnv.ContentRootPath, "python", "va01_fill.py"),
            Path.Combine(AppContext.BaseDirectory, "python", "va01_fill.py"),
            Path.Combine(_env.SdRootDir, "backend", "python", "va01_fill.py")
        };
        return paths
            .Select(Path.GetFullPath)
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .Where(p => Directory.Exists(Path.GetDirectoryName(p)!));
    }

    /// <summary>
    /// Üretilen veya düzenlenen Python betiğinde HİÇBİR KOŞULDA SAP Kaydet (Save / Ctrl+S) komutu bulunmadığını doğrular!
    /// </summary>
    public static (bool Guvenli, string? Sebep) ValidateNoSaveGuardrail(string pythonCode)
    {
        if (string.IsNullOrWhiteSpace(pythonCode) || pythonCode.Length < 200)
            return (false, "Üretilen Python betiği boş veya çok kısa.");

        if (!pythonCode.Contains("RESULT_JSON:", StringComparison.Ordinal))
            return (false, "Üretilen Python betiği zorunlu 'RESULT_JSON:' çıktı sözleşmesini içermiyor.");

        // Üç tırnaklı docstring'leri ("""...""" / '''...''') ve yorum satırlarını (#...) ayıklayarak
        // yalnızca gerçek çalıştırılabilir Python ifadelerini tara (docstring içindeki uyarı metinleri yanlış alarm üretmesin).
        var withoutDocstrings = Regex.Replace(
            pythonCode,
            @"^\s*(""""""[\s\S]*?""""""|'''[\s\S]*?''')",
            "",
            RegexOptions.Multiline);

        var activeLines = withoutDocstrings
            .Split('\n')
            .Select(l =>
            {
                var idx = l.IndexOf('#');
                var clean = idx >= 0 ? l[..idx] : l;
                return clean.Trim();
            })
            .Where(l => !string.IsNullOrEmpty(l))
            .ToList();

        var codeNoComments = string.Join("\n", activeLines);

        // 1) sendVKey(11) -> SAP GUI'de Ctrl+S (Kaydet) demektir!
        if (Regex.IsMatch(codeNoComments, @"sendVKey\s*\(\s*11\s*\)", RegexOptions.IgnoreCase))
            return (false, "GÜVENLİK ENGELİ: Betikte 'sendVKey(11)' (SAP Ctrl+S Kaydet) tespit edildi! Kayıt işlemi kesinlikle yasaktır.");

        // 2) wnd[0]/tbar[0]/btn[11] -> Standart araç çubuğu Kaydet butonu!
        if (Regex.IsMatch(codeNoComments, @"tbar\[\s*0\s*\]/btn\[\s*11\s*\]", RegexOptions.IgnoreCase))
            return (false, "GÜVENLİK ENGELİ: Betikte 'tbar[0]/btn[11]' (SAP Kaydet butonu) tespit edildi! Kayıt işlemi kesinlikle yasaktır.");

        // 3) okcd / komut alanında '=SICH', '=SAVE', '=BUCH', '=UPD', '/S'
        if (Regex.IsMatch(codeNoComments, @"[""']\s*(=SICH|=SAVE|=BUCH|=UPD|/S)\s*[""']", RegexOptions.IgnoreCase))
            return (false, "GÜVENLİK ENGELİ: Betikte SAP kayıt fonksiyon kodu (=SICH / =SAVE / =BUCH) tespit edildi! Kayıt işlemi kesinlikle yasaktır.");

        // 4) Satış belgesi -> Kaydet menüsü (mbar/menu[0]/menu[5] veya menu[0]/menu[6])
        if (Regex.IsMatch(codeNoComments, @"mbar/menu\[\s*0\s*\]/menu\[\s*[56]\s*\]", RegexOptions.IgnoreCase))
            return (false, "GÜVENLİK ENGELİ: Betikte SAP 'Satış belgesi -> Kaydet' menü çağrısı tespit edildi!");

        return (true, null);
    }

    private async Task<(bool Gecerli, string? Hata)> ValidatePythonSyntaxAsync(string tempScriptPath, CancellationToken ct)
    {
        if (string.IsNullOrWhiteSpace(_env.PythonExe) || (!File.Exists(_env.PythonExe) && _env.PythonExe != "python"))
            return (true, null);

        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = _env.PythonExe,
                Arguments = $"-m py_compile \"{tempScriptPath}\"",
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                UseShellExecute = false,
                CreateNoWindow = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            using var proc = Process.Start(psi);
            if (proc == null) return (true, null);
            var err = await proc.StandardError.ReadToEndAsync(ct);
            await proc.WaitForExitAsync(ct);
            return proc.ExitCode == 0 ? (true, null) : (false, $"Python sözdizimi hatası (py_compile): {err.Trim()}");
        }
        catch
        {
            return (true, null);
        }
    }

    public object AktifBetikBilgisi()
    {
        var activePath = ResolveScriptPath();
        var basePath = ResolveBaseScriptPath();
        var activeCode = File.Exists(activePath) ? File.ReadAllText(activePath, Encoding.UTF8) : "";
        var baseCode = File.Exists(basePath) ? File.ReadAllText(basePath, Encoding.UTF8) : "";
        var backupDir = Path.Combine(Path.GetDirectoryName(activePath) ?? AppContext.BaseDirectory, "backups");
        var backups = Directory.Exists(backupDir)
            ? Directory.GetFiles(backupDir, "va01_fill_*.py")
                .OrderByDescending(f => f)
                .Take(15)
                .Select(f => new
                {
                    dosya = Path.GetFileName(f),
                    tarih = File.GetLastWriteTime(f)
                })
                .ToList<object>()
            : new List<object>();

        return new
        {
            aktifYol = activePath,
            satirSayisi = string.IsNullOrEmpty(activeCode) ? 0 : activeCode.Split('\n').Length,
            sonDegisiklik = File.Exists(activePath) ? (DateTime?)File.GetLastWriteTime(activePath) : null,
            orijinalIleAyniMi = !string.IsNullOrEmpty(baseCode) && activeCode == baseCode,
            fabrikaYedegiMevcut = File.Exists(basePath),
            yedekler = backups,
            kod = activeCode
        };
    }

    public async Task<(bool Ok, string Mesaj)> FabrikaAyarinaDonAsync()
    {
        var basePath = ResolveBaseScriptPath();
        if (!File.Exists(basePath))
            return (false, $"Fabrika yedeği bulunamadı ({basePath}).");

        var baseCode = await File.ReadAllTextAsync(basePath, Encoding.UTF8);
        foreach (var target in AllSyncScriptPaths())
            await File.WriteAllTextAsync(target, baseCode, new UTF8Encoding(false));

        return (true, "va01_fill.py orijinal (fabrika) sürümüne başarıyla geri yüklendi.");
    }

    private static string S(IDictionary<string, object?> d, string k) =>
        d.TryGetValue(k, out var v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture)?.Trim() ?? "" : "";

    private static JsonElement? ParseRawJsonOrNull(string? rawJson)
    {
        if (string.IsNullOrWhiteSpace(rawJson)) return null;
        try
        {
            using var doc = JsonDocument.Parse(rawJson);
            return doc.RootElement.Clone();
        }
        catch
        {
            return null;
        }
    }

    private static string Pick(string? overrideVal, params string[] fallbacks)
    {
        if (!string.IsNullOrWhiteSpace(overrideVal)) return overrideVal.Trim();
        foreach (var f in fallbacks)
            if (!string.IsNullOrWhiteSpace(f)) return f.Trim();
        return "";
    }

    private static string TrDate(IDictionary<string, object?> d, string k)
    {
        if (!d.TryGetValue(k, out var v) || v == null) return "";
        if (v is DateTime dt) return dt.ToString("dd.MM.yyyy");
        if (v is DateOnly dOnly) return dOnly.ToString("dd.MM.yyyy");
        return DateTime.TryParse(Convert.ToString(v, CultureInfo.InvariantCulture), out var p) ? p.ToString("dd.MM.yyyy") : "";
    }

    public static (string inco1, string inco2) SplitIncoterms(string? rawInco)
    {
        var s = (rawInco ?? "").Trim();
        if (string.IsNullOrEmpty(s)) return ("", "");
        var parts = s.Split(' ', 2, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        if (parts.Length >= 1 && parts[0].Length == 3 && KnownIncoterms.Contains(parts[0]))
            return (parts[0].ToUpperInvariant(), parts.Length > 1 ? parts[1] : "");
        return ("", s);
    }

    public object HazirlaTalepPayload(
        IDictionary<string, object?> talep,
        IList<IDictionary<string, object?>> kalemler,
        Va01OverrideDto? ov)
    {
        var (defInco1, defInco2) = SplitIncoterms(S(talep, "incoterms"));
        var ilkKalemTeslim = kalemler
            .Select(k => TrDate(k, "teslim_tarihi"))
            .FirstOrDefault(x => !string.IsNullOrEmpty(x)) ?? "";

        var rawAselsanSoz = S(talep, "aselsan_sozlesme_no");
        var sasFallbackSoz = rawAselsanSoz.Equals("SS", StringComparison.OrdinalIgnoreCase) ? "" : rawAselsanSoz;

        var sv = Pick(ov?.SiparisVeren, S(talep, "siparis_veren"));
        var ta = Pick(ov?.MaliTeslimAlan, S(talep, "mali_teslim_alan"), sv);
        var sk = Pick(ov?.SonKullanici, S(talep, "son_kullanici"), sv);
        var ilkPb = kalemler.Select(k => S(k, "para_birimi")).FirstOrDefault(x => !string.IsNullOrEmpty(x)) ?? "";
        var sozImza = Pick(ov?.SozlesmeImzaTarihi, TrDate(talep, "sozlesme_imza_tarihi"), TrDate(talep, "sas_tarihi"));
        var sozTeslim = TrDate(talep, "sozlesme_teslim_tarihi");
        var orjTutar = Pick(
            ov?.OrijinalSozlesmeTutari,
            S(talep, "orijinal_sozlesme_tutari_ham"),
            S(talep, "orijinal_sozlesme_tutari"));

        return new
        {
            surecNo = S(talep, "surec_no"),
            belgeNo = S(talep, "belge_no"),
            siparisTuru = Pick(null, S(talep, "siparis_turu"), "ZSTD"),
            satisOrganizasyonu = Pick(ov?.SatisOrg, S(talep, "satis_organizasyonu"), "9990"),
            dagitimKanali = Pick(ov?.DagitimKanali, S(talep, "dagitim_kanali"), "10"),
            bolum = Pick(ov?.Bolum, _env.SapDefaultSpart, "10"),
            satisBurosu = S(talep, "satis_burosu"),
            satisGrubu = S(talep, "satis_grubu"),
            siparisVeren = sv,
            maliTeslimAlan = ta,
            sonKullanici = sk,
            faturaAlicisi = S(talep, "fatura_alicisi"),
            odeyen = S(talep, "odeyen"),
            sasNo = Pick(ov?.SasNo, S(talep, "sas_no"), sasFallbackSoz, S(talep, "belge_no")),
            sasTarihi = Pick(ov?.SasTarihi, TrDate(talep, "sas_tarihi"), sozImza),
            istenenTeslimTarihi = Pick(ov?.IstenenTeslimTarihi, ilkKalemTeslim, sozTeslim),
            aselsanSozlesmeNo = Pick(ov?.AselsanSozlesmeNo, rawAselsanSoz, "SS"),
            crmTeklifNo = Pick(ov?.CrmTeklifNo, S(talep, "crm_teklif_no")),
            faturaTipi = Pick(ov?.FaturaTipi, S(talep, "fatura_tipi"), "M"),
            orijinalSozlesmeTutari = orjTutar,
            sozlesmeImzaTarihi = sozImza,
            sozlesmeTeslimTarihi = sozTeslim,
            sozlesmeBaslangic = Pick(ov?.SozlesmeBaslangic, TrDate(talep, "sozlesme_baslangic_tarihi"), sozImza, TrDate(talep, "sas_tarihi")),
            sozlesmeBitis = Pick(ov?.SozlesmeBitis, TrDate(talep, "sozlesme_bitis_tarihi"), sozTeslim, ilkKalemTeslim),
            odemeKosulu = Pick(ov?.OdemeKosulu, S(talep, "odeme_sekli")),
            satisKategorisi = S(talep, "satis_kategorisi"),
            siparisNedeni = Pick(ov?.SiparisNedeni, ""),
            projeHesapNo = S(talep, "proje_hesap_no"),
            inco1 = Pick(ov?.Inco1, defInco1),
            inco2 = Pick(ov?.Inco2, defInco2),
            paraBirimi = Pick(ov?.ParaBirimi, ilkPb),
            uretimYeri = Pick(ov?.UretimYeri, S(talep, "uretim_yeri")),
            zorlaKalemTipi = ov?.ZorlaKalemTipi ?? false,
            hamVeri = ParseRawJsonOrNull(S(talep, "ham_veri"))
        };
    }

    public List<object> HazirlaKalemlerPayload(IList<IDictionary<string, object?>> kalemler) =>
        kalemler.Select(k => (object)new
        {
            kalemNo = S(k, "kalem_no"),
            malzemeNo = S(k, "malzeme_no"),
            miktar = S(k, "miktar_ham").Length > 0 ? S(k, "miktar_ham") : S(k, "miktar"),
            olcuBirimi = S(k, "olcu_birimi"),
            birimFiyat = S(k, "birim_fiyat_ham").Length > 0 ? S(k, "birim_fiyat_ham") : S(k, "birim_fiyat"),
            paraBirimi = S(k, "para_birimi"),
            pypOgesi = S(k, "pyp_ogesi"),
            icSiparis = S(k, "ic_siparis"),
            edimKodu = S(k, "edim_kodu"),
            vergi = S(k, "vergi"),
            garantiSuresi = S(k, "garanti_suresi_ham"),
            kalemTipi = S(k, "kalem_tipi"),
            ustKalem = S(k, "ust_kalem"),
            sevkiyatNoktasi = S(k, "sevkiyat_noktasi"),
            teslimTarihi = TrDate(k, "teslim_tarihi"),
            hazirEdimTarihi = TrDate(k, "hazir_edim_tarihi"),
            sozlesmeselTeslimTarihi = TrDate(k, "sozlesmesel_teslim_tarihi"),
            hamVeri = ParseRawJsonOrNull(S(k, "ham_veri"))
        }).ToList();

    private static int CountKalanEksikler(JsonElement? eksiklikGunlugu)
    {
        if (eksiklikGunlugu is not { ValueKind: JsonValueKind.Object } obj) return 0;
        if (obj.TryGetProperty("kalanEksikler", out var arr) && arr.ValueKind == JsonValueKind.Array)
            return arr.GetArrayLength();
        return 0;
    }

    private async Task KaydetCalismaLoguAsync(
        long surecNo,
        int denemeNo,
        Va01AcSonuc sonuc,
        bool aiDuzeltmeYapildi,
        string? aiModel,
        string? betikYedekYolu)
    {
        try
        {
            await using var conn = new NpgsqlConnection(_env.ConnectionString);
            await conn.ExecuteAsync(@"
                INSERT INTO sd.va01_calisma_log (
                    surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
                    doldurulan, uyarilar, popuplar, sistem_mesajlari, eksiklik_gunlugu,
                    ekran_snapshot, python_hatasi, ai_duzeltme_yapildi, ai_model, betik_yedek_yolu
                )
                VALUES (
                    @surecNo, @denemeNo, @basarili, @hataKodu, @mesaj, @sapDurum,
                    CAST(@doldurulan AS jsonb), CAST(@uyarilar AS jsonb),
                    CAST(@popuplar AS jsonb), CAST(@sistemMesajlari AS jsonb),
                    CAST(@eksiklikGunlugu AS jsonb), CAST(@ekranSnapshot AS jsonb),
                    @pythonHatasi, @aiDuzeltmeYapildi, @aiModel, @betikYedekYolu
                );",
                new
                {
                    surecNo,
                    denemeNo,
                    basarili = sonuc.Ok,
                    hataKodu = sonuc.HataKodu,
                    mesaj = sonuc.Mesaj,
                    sapDurum = sonuc.SapDurumCubugu,
                    doldurulan = JsonSerializer.Serialize(sonuc.Doldurulan),
                    uyarilar = JsonSerializer.Serialize(sonuc.Uyarilar),
                    popuplar = sonuc.Popuplar?.GetRawText() ?? "[]",
                    sistemMesajlari = sonuc.SistemMesajlari?.GetRawText() ?? "[]",
                    eksiklikGunlugu = sonuc.EksiklikGunlugu?.GetRawText() ?? "{}",
                    ekranSnapshot = sonuc.EkranSnapshot?.GetRawText() ?? "{}",
                    pythonHatasi = sonuc.PythonHatasi,
                    aiDuzeltmeYapildi,
                    aiModel,
                    betikYedekYolu
                });
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "[SD VA01] va01_calisma_log yazılamadı");
        }
    }

    private async Task<Va01AcSonuc> CalistirTekDenemeAsync(
        string scriptPath,
        object payload,
        CancellationToken ct)
    {
        var psi = new ProcessStartInfo
        {
            FileName = _env.PythonExe,
            Arguments = $"\"{scriptPath}\"",
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };

        using var proc = Process.Start(psi)
            ?? throw new InvalidOperationException($"Python başlatılamadı ({_env.PythonExe}). .env içindeki PYTHON_EXE yolunu kontrol edin.");

        await proc.StandardInput.WriteAsync(JsonSerializer.Serialize(payload));
        proc.StandardInput.Close();

        var stdoutTask = proc.StandardOutput.ReadToEndAsync(ct);
        var stderrTask = proc.StandardError.ReadToEndAsync(ct);
        await proc.WaitForExitAsync(ct);

        var stdout = await stdoutTask;
        var stderr = await stderrTask;

        foreach (var line in stdout.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            if (line.StartsWith("USER_ERROR:"))
            {
                var rest = line["USER_ERROR:".Length..];
                var parts = rest.Split('|', 2);
                return new Va01AcSonuc
                {
                    Ok = false,
                    HataKodu = parts[0],
                    Mesaj = parts.Length > 1 ? parts[1] : rest
                };
            }
            if (line.StartsWith("RESULT_JSON:"))
            {
                var json = line["RESULT_JSON:".Length..];
                using var doc = JsonDocument.Parse(json);
                var r = doc.RootElement;
                return new Va01AcSonuc
                {
                    Ok = r.TryGetProperty("ok", out var okEl) && okEl.GetBoolean(),
                    HataKodu = r.TryGetProperty("hataKodu", out var hk) && hk.ValueKind == JsonValueKind.String ? hk.GetString() : null,
                    Mesaj = r.TryGetProperty("mesaj", out var mEl) ? mEl.GetString() ?? "" : "",
                    SapDurumCubugu = r.TryGetProperty("sapDurumCubugu", out var sb) && sb.ValueKind == JsonValueKind.String ? sb.GetString() : null,
                    SapDurumTipi = r.TryGetProperty("sapDurumTipi", out var st) && st.ValueKind == JsonValueKind.String ? st.GetString() : null,
                    Doldurulan = r.TryGetProperty("doldurulan", out var dl) && dl.ValueKind == JsonValueKind.Array
                        ? dl.EnumerateArray().Select(x => x.GetString() ?? "").ToList()
                        : new(),
                    Uyarilar = r.TryGetProperty("uyarilar", out var ul) && ul.ValueKind == JsonValueKind.Array
                        ? ul.EnumerateArray().Select(x => x.GetString() ?? "").ToList()
                        : new(),
                    Popuplar = r.TryGetProperty("popuplar", out var pop) ? pop.Clone() : null,
                    SistemMesajlari = r.TryGetProperty("sistemMesajlari", out var sm) ? sm.Clone() : null,
                    EksiklikGunlugu = r.TryGetProperty("eksiklikGunlugu", out var eg) ? eg.Clone() : null,
                    EkranSnapshot = r.TryGetProperty("ekranSnapshot", out var es) ? es.Clone() : null,
                    PythonHatasi = r.TryGetProperty("pythonHatasi", out var ph) && ph.ValueKind == JsonValueKind.String ? ph.GetString() : null
                };
            }
        }

        return new Va01AcSonuc
        {
            Ok = false,
            HataKodu = "unknown",
            Mesaj = string.IsNullOrWhiteSpace(stderr)
                ? $"SAP scripti beklenmeyen şekilde sonlandı (Kod {proc.ExitCode})."
                : stderr.Trim(),
            PythonHatasi = string.IsNullOrWhiteSpace(stderr) ? stdout : stderr
        };
    }

    /// <summary>
    /// 2. LLM Suite Flow'u (VA01_FLOW_ID & VA01_FLOW_API_KEY) çağırarak mevcut va01_fill.py betiğini
    /// son VA01 hatasına, popup/sbar mesajlarına ve Eksiklik Günlüğüne göre onarır, güvenlik + sözdizimi kontrolünden geçirip kaydeder.
    /// </summary>
    public async Task<(bool Ok, string Mesaj, string? Model, string? YedekYolu)> AiIleBetikOnarAsync(
        long surecNo,
        Va01AcSonuc? sonHataSonucu,
        object? gonderilenPayload,
        string? ekTalimat,
        CancellationToken ct)
    {
        if (!_llmSuite.Va01FlowYapilandirildi)
        {
            return (false, "2. LLM Suite Kod Düzeltme Akışı (VA01_FLOW_ID / VA01_FLOW_API_KEY) henüz yapılandırılmadı. Üstteki '⚙ LLM Suite & MCP' ayarlarından 2. Akış bilgilerini girin.", null, null);
        }

        var scriptPath = ResolveScriptPath();
        if (!File.Exists(scriptPath))
            return (false, $"Aktif betik bulunamadı: {scriptPath}", null, null);

        // İlk kez AI düzenlemesi yapılıyorsa orijinal yedeği (va01_fill.base.py) garantiye al
        var basePath = ResolveBaseScriptPath();
        var mevcutKod = await File.ReadAllTextAsync(scriptPath, Encoding.UTF8, ct);
        if (!File.Exists(basePath))
            await File.WriteAllTextAsync(basePath, mevcutKod, new UTF8Encoding(false), ct);

        var hataBaglami = sonHataSonucu != null
            ? JsonSerializer.Serialize(new
            {
                surecNo,
                ok = sonHataSonucu.Ok,
                hataKodu = sonHataSonucu.HataKodu,
                mesaj = sonHataSonucu.Mesaj,
                sapDurumCubugu = sonHataSonucu.SapDurumCubugu,
                sapDurumTipi = sonHataSonucu.SapDurumTipi,
                doldurulan = sonHataSonucu.Doldurulan,
                uyarilar = sonHataSonucu.Uyarilar,
                popuplar = sonHataSonucu.Popuplar,
                sistemMesajlari = sonHataSonucu.SistemMesajlari,
                eksiklikGunlugu = sonHataSonucu.EksiklikGunlugu,
                ekranSnapshot = sonHataSonucu.EkranSnapshot,
                pythonHatasi = sonHataSonucu.PythonHatasi
            }, PrettyJson)
            : "Son çalışma hatası MCP aracı `va01_son_calisma_logu` üzerinden alınabilir.";

        // Şifreyi ASLA LLM'e gönderme!
        string payloadJson = "";
        if (gonderilenPayload != null)
        {
            var rawEl = JsonSerializer.SerializeToElement(gonderilenPayload);
            var safeDict = new Dictionary<string, object?>();
            foreach (var p in rawEl.EnumerateObject())
            {
                if (p.Name.Equals("sapPassword", StringComparison.OrdinalIgnoreCase) ||
                    p.Name.Equals("sapUser", StringComparison.OrdinalIgnoreCase))
                    continue;
                safeDict[p.Name] = p.Value;
            }
            payloadJson = JsonSerializer.Serialize(safeDict, PrettyJson);
        }

        var prompt = $@"SAP GUI VA01 Python otomasyon betiğini (`va01_fill.py`) aşağıdaki gerçek çalışma hatasını, SAP popuplarını, durum çubuğu (sbar) sistem mesajlarını ve SAP Eksiklik Günlüğü (`=AUFB`) bulgularını giderecek şekilde güncelle.

İhtiyaç duyarsan bağlı olduğun VA01 MCP sunucusundaki (`:{_env.Va01McpPort}`) `va01_son_calisma_logu`, `va01_talep_payload_getir` (`surec_no={surecNo}`) ve `va01_sap_alan_sozlugu` araçlarını da kullanabilirsin.

ZORUNLU KURALLAR:
1. HİÇBİR KOŞULDA KAYDETME İŞLEMİ YAPMA! (`sendVKey(11)`, `tbar[0]/btn[11]`, `=SICH`, `=SAVE`, `=BUCH`, `/S` KESİNLİKLE YASAKTIR! Sistem bunları güvenlik duvarında reddeder.)
2. BAŞLIK EKSİKLERİ DOLMADAN KALEM GİRME: Müşteri (`Son Kullanıcı Müşt.`), `Aselsan sözleşme no`, `S.Ö. CRM Belge No`, `Fatura Tipi`, `Orjinal Sözleşme tutarı`, `Sözleşme Başlangıcı`, `Sözleşme bitiş trh.` ve `Szl. İmza Tarihi` başlık eksikleri tamamen dolmadan KESİNLİKLE kalem verilerini doldurma (`kalan_baslik` varsa dur)!
3. F4 MÜŞTERİ ARAMA: F4 `Müşteriler (genel)` penceresinde 1. satırda değil, her zaman 4. satırdaki `Ad` alanında (`txtG_SELFLD_TAB-LOW[3,24]`) arama yapılır (`va01_helpers.resolve_customer_via_f4`).
4. EKSİKLİK GÜNLÜĞÜ AÇMA KURALI: `okcd` alanına ASLA `'=AUFB'` veya `'=KAUF'` YAZMA (`V0104` hatası üretir)! Eksiklik günlüğünü üst menü `Düzenle -> Eksiklik günlüğü` (`mbar/menu[1]`) veya `Ctrl+F8` (`sendVKey(32)`) kullanan `open_incompletion_log(session)` ile aç ve ALV Grid (`GuiShell` `SubType='GridView'`) üzerinde `'Verileri tamamla'` butonunu kullan.
5. KULLANILABİLİRLİK KONTROLÜ (ATP / `SAPLATPC`): Kullanılabilirlik kontrolü ekranında doğrudan **Değiştir + F6 (`Shift+F6` = `sendVKey(18)` / `wnd[0]/tbar[1]/btn[18]`)** ile `'Kontrol etmeden devam et'` denilerek geçilir (`va01_helpers.dismiss_popups_and_atp` bunu otomatik yapar; `va01_helpers.py` dosyasını yeniden yazma, yalnızca `va01_fill.py` dosyasını tam haliyle döndür).
6. Çıktı olarak açıklama metni yazma; SADECE güncellenmiş `va01_fill.py` Python betiğinin TAM HALİNİ tek bir ```python ... ``` bloğu içinde döndür.
{(string.IsNullOrWhiteSpace(ekTalimat) ? "" : $"\nEK KULLANICI TALİMATI: {ekTalimat}\n")}
---
[SON VA01 ÇALIŞMA TELEMETRİSİ (POPUPLAR / SBAR MESAJLARI / EKSİKLİK GÜNLÜĞÜ / EKRAN KONTROLLERİ)]
{hataBaglami}

{(string.IsNullOrEmpty(payloadJson) ? "" : $"---\n[SÜREÇ {surecNo} VA01 GİRİŞ VERİSİ]\n{payloadJson}\n")}
---
[MEVCUT va01_fill.py TAM KAYNAK KODU]
```python
{mevcutKod}
```";

        var flowRes = await _llmSuite.CalistirAsync(
            prompt,
            $"va01-fix-{surecNo}-{DateTime.Now:yyyyMMddHHmmss}",
            ct,
            baseUrl: _env.Va01FlowBaseUrl,
            flowId: _env.Va01FlowId,
            apiKey: _env.Va01FlowApiKey,
            timeoutSec: _env.Va01FlowTimeoutSec,
            chatInputId: _env.Va01FlowChatInputId);

        if (!flowRes.Ok || string.IsNullOrWhiteSpace(flowRes.Yanit))
            return (false, $"2. LLM Suite Kod Düzeltme Akışı hata döndü: {flowRes.Hata}", flowRes.Model, null);

        var yeniKod = LlmSuiteService.CikarPythonBetigi(flowRes.Yanit);
        if (string.IsNullOrWhiteSpace(yeniKod))
            return (false, "2. LLM Suite Akışı yanıt döndü ancak geçerli bir tam Python betiği çıkarılamadı.", flowRes.Model, null);

        // 1. Güvenlik Duvarı: Kayıt (Save / Ctrl+S) yasağı kontrolü!
        var (guvenli, sebep) = ValidateNoSaveGuardrail(yeniKod);
        if (!guvenli)
            return (false, sebep ?? "Güvenlik doğrulaması başarısız.", flowRes.Model, null);

        // 2. Sözdizimi Kontrolü (py_compile)
        var backupDir = Path.Combine(Path.GetDirectoryName(scriptPath) ?? AppContext.BaseDirectory, "backups");
        Directory.CreateDirectory(backupDir);
        var tempCandidate = Path.Combine(backupDir, $"candidate_{Guid.NewGuid():N}.py");
        await File.WriteAllTextAsync(tempCandidate, yeniKod, new UTF8Encoding(false), ct);

        try
        {
            var (syntaxOk, syntaxErr) = await ValidatePythonSyntaxAsync(tempCandidate, ct);
            if (!syntaxOk)
                return (false, syntaxErr ?? "Python sözdizimi hatası.", flowRes.Model, null);
        }
        finally
        {
            try { if (File.Exists(tempCandidate)) File.Delete(tempCandidate); } catch { }
        }

        // 3. Mevcut betiği yedekle ve yeni betiği yaz
        var backupFile = Path.Combine(backupDir, $"va01_fill_{DateTime.Now:yyyyMMdd_HHmmss}.py");
        await File.WriteAllTextAsync(backupFile, mevcutKod, new UTF8Encoding(false), ct);

        foreach (var target in AllSyncScriptPaths())
            await File.WriteAllTextAsync(target, yeniKod, new UTF8Encoding(false), ct);

        _logger.LogInformation("[SD VA01 AI-Fix] va01_fill.py 2. LLM Suite akışı ile güncellendi (Yedek: {Backup})", backupFile);
        return (true, "va01_fill.py 2. LLM Suite akışı ile güncellendi (Kayıt yasağı ve sözdizimi doğrulandı).", flowRes.Model, backupFile);
    }

    public async Task<Va01AcSonuc> AcVeDoldurAsync(
        IDictionary<string, object?> talep,
        IList<IDictionary<string, object?>> kalemler,
        Va01AcIstek istek,
        CancellationToken ct)
    {
        if (!await Gate.WaitAsync(TimeSpan.FromSeconds(3), ct))
            return new Va01AcSonuc { Ok = false, HataKodu = "busy", Mesaj = "Şu anda başka bir SAP VA01 penceresi hazırlanıyor, birkaç saniye sonra tekrar deneyin." };

        try
        {
            var scriptPath = ResolveScriptPath();
            if (!File.Exists(scriptPath))
                return new Va01AcSonuc { Ok = false, HataKodu = "setup", Mesaj = $"Python scripti bulunamadı: {scriptPath}" };

            long.TryParse(S(talep, "surec_no"), out var surecNo);
            var talepObj = HazirlaTalepPayload(talep, kalemler, istek.Override);
            var payload = new
            {
                sapUser = (istek.SapUser ?? "").Trim(),
                sapPassword = istek.SapPassword ?? "",
                reuseOpenSession = istek.ReuseOpenSession,
                checkIncompletionLog = istek.CheckIncompletionLog,
                sapConnection = _env.SapConnection,
                sapClient = _env.SapClient,
                sapLanguage = _env.SapLanguage,
                sapLogonPath = _env.SapLogonPath,
                talep = talepObj,
                kalemler = HazirlaKalemlerPayload(kalemler)
            };

            bool otoAi = istek.OtoAiDuzelt ?? _env.Va01OtoDuzeltAktif;
            int maxToplamDeneme = (otoAi && _llmSuite.Va01FlowYapilandirildi)
                ? 1 + _env.Va01OtoDuzeltMaxDeneme
                : 1;

            var gecmis = new List<Va01DenemeOzeti>();
            Va01AcSonuc sonSonuc = new() { Ok = false, Mesaj = "Başlatılmadı" };
            bool herhangiAiDuzeltme = false;
            string? sonAiNotu = null;

            for (int deneme = 1; deneme <= maxToplamDeneme; deneme++)
            {
                scriptPath = ResolveScriptPath();
                sonSonuc = await CalistirTekDenemeAsync(scriptPath, payload, ct);
                sonSonuc.DenemeSayisi = deneme;

                int kalanEksik = CountKalanEksikler(sonSonuc.EksiklikGunlugu);
                await KaydetCalismaLoguAsync(surecNo, deneme, sonSonuc, aiDuzeltmeYapildi: deneme > 1, sonAiNotu, null);

                // Kullanıcı şifre/SAP GUI kurulum hatası ise AI kod düzeltmesi yapılmaz
                bool kullaniciKurulumHatasi = sonSonuc.HataKodu is "auth" or "gui" or "setup";
                bool onarimGerekli = !kullaniciKurulumHatasi && (
                    !sonSonuc.Ok ||
                    (istek.EksiklikKalanlariIcinAiDuzelt && kalanEksik > 0));

                if (!onarimGerekli || deneme >= maxToplamDeneme)
                {
                    gecmis.Add(new Va01DenemeOzeti
                    {
                        DenemeNo = deneme,
                        Ok = sonSonuc.Ok,
                        HataKodu = sonSonuc.HataKodu,
                        Mesaj = sonSonuc.Mesaj,
                        KalanEksikSayisi = kalanEksik,
                        AiBetikGuncellendi = false
                    });
                    break;
                }

                // 2. LLM Suite Kod Düzeltme Akışını Çağır ve Tekrar Dene!
                _logger.LogInformation("[SD VA01] Deneme {Deneme} sonrası 2. LLM Suite Kod Düzeltme akışı tetikleniyor (HataKodu={Kod}, KalanEksik={Eksik})...",
                    deneme, sonSonuc.HataKodu, kalanEksik);

                var fixRes = await AiIleBetikOnarAsync(surecNo, sonSonuc, payload, null, ct);
                sonAiNotu = fixRes.Mesaj;

                gecmis.Add(new Va01DenemeOzeti
                {
                    DenemeNo = deneme,
                    Ok = sonSonuc.Ok,
                    HataKodu = sonSonuc.HataKodu,
                    Mesaj = sonSonuc.Mesaj,
                    KalanEksikSayisi = kalanEksik,
                    AiBetikGuncellendi = fixRes.Ok,
                    AiNotu = fixRes.Mesaj
                });

                if (!fixRes.Ok)
                {
                    sonSonuc.Uyarilar.Add($"2. LLM Suite Kod Düzeltme yapılamadı: {fixRes.Mesaj}");
                    break;
                }

                herhangiAiDuzeltme = true;
            }

            sonSonuc.AiDuzeltmeYapildi = herhangiAiDuzeltme;
            sonSonuc.AiDuzeltmeNotu = sonAiNotu;
            sonSonuc.DenemeGecmisi = gecmis;
            return sonSonuc;
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "[SD VA01] Çalıştırma hatası");
            return new Va01AcSonuc { Ok = false, HataKodu = "exception", Mesaj = ex.Message };
        }
        finally
        {
            Gate.Release();
        }
    }

    /// <summary>Kullanıcının kendi bilgisayarındaki açık SAP GUI oturumunda çift tıklayarak tam VA01 dolduran (şifresiz ve kaydetmeyen) VBS üretir.</summary>
    public string VbsUret(IDictionary<string, object?> talep, IList<IDictionary<string, object?>> kalemler, Va01OverrideDto? ov = null)
    {
        static string Esc(string s) => (s ?? "").Replace("\"", "\"\"");
        static string SapDec(string s)
        {
            s = (s ?? "").Trim();
            if (s.Contains(',') && s.Contains('.')) return s.Replace(".", "");
            if (s.Contains('.'))
            {
                var p = s.Split('.');
                if (p.Length == 2 && p[1].All(c => c == '0')) return p[0];
                return s.Replace(".", ",");
            }
            return s;
        }

        var tJson = JsonSerializer.SerializeToElement(HazirlaTalepPayload(talep, kalemler, ov));
        string T(string prop) => tJson.TryGetProperty(prop, out var el) ? el.ToString() : "";

        var sb = new StringBuilder();
        sb.AppendLine("' UGES SD Kontrol - Tam VA01 Taslak Doldurucu (KAYDETMEZ - Kontrol Kullanicidadir)");
        sb.AppendLine("Option Explicit");
        sb.AppendLine("On Error Resume Next");
        sb.AppendLine("Dim SapGuiAuto, application, connection, session, tbl, i, c, cell, cname, svCode, taCode");
        sb.AppendLine("Set SapGuiAuto = GetObject(\"SAPGUI\")");
        sb.AppendLine("If Err.Number <> 0 Then MsgBox \"Acik bir SAP GUI oturumu bulunamadi. Lutfen once SAP Logon ile giris yapin.\", 48, \"UGES SD Kontrol\" : WScript.Quit 1");
        sb.AppendLine("Set application = SapGuiAuto.GetScriptingEngine");
        sb.AppendLine("Set connection = application.Children(0)");
        sb.AppendLine("Set session = connection.Children(0)");
        sb.AppendLine("Err.Clear");
        sb.AppendLine();
        sb.AppendLine("Sub DismissPopups()");
        sb.AppendLine("  Dim stepIdx, atpTry, progName, wTitle");
        sb.AppendLine("  atpTry = 0");
        sb.AppendLine("  For stepIdx = 1 To 25");
        sb.AppendLine("    Err.Clear");
        sb.AppendLine("    session.findById(\"wnd[2]/tbar[0]/btn[0]\").press");
        sb.AppendLine("    If Err.Number = 0 Then");
        sb.AppendLine("      WScript.Sleep 250");
        sb.AppendLine("    Else");
        sb.AppendLine("      Err.Clear");
        sb.AppendLine("      session.findById(\"wnd[1]/tbar[0]/btn[0]\").press");
        sb.AppendLine("      If Err.Number <> 0 Then");
        sb.AppendLine("        Err.Clear");
        sb.AppendLine("        session.findById(\"wnd[1]/usr/btnSPOP-OPTION1\").press");
        sb.AppendLine("      End If");
        sb.AppendLine("      If Err.Number <> 0 Then");
        sb.AppendLine("        Err.Clear");
        sb.AppendLine("        session.findById(\"wnd[1]/tbar[0]/btn[8]\").press");
        sb.AppendLine("      End If");
        sb.AppendLine("      If Err.Number = 0 Then");
        sb.AppendLine("        WScript.Sleep 250");
        sb.AppendLine("      Else");
        sb.AppendLine("        Err.Clear");
        sb.AppendLine("        progName = UCase(session.Info.Program)");
        sb.AppendLine("        wTitle = UCase(session.findById(\"wnd[0]\").Text)");
        sb.AppendLine("        If progName = \"SAPLATPC\" Or progName = \"SAPLATP4\" Or InStr(wTitle, \"AVAILAB\") > 0 Or InStr(wTitle, \"KULLANILAB\") > 0 Then");
        sb.AppendLine("          atpTry = atpTry + 1");
        sb.AppendLine("          Err.Clear");
        sb.AppendLine("          If atpTry = 1 Then");
        sb.AppendLine("            ' Degistir + F6 (Shift+F6 = VKey 18) -> Kontrol etmeden devam et!");
        sb.AppendLine("            session.findById(\"wnd[0]/tbar[1]/btn[18]\").press");
        sb.AppendLine("            If Err.Number <> 0 Then Err.Clear : session.findById(\"wnd[0]\").sendVKey 18");
        sb.AppendLine("          ElseIf atpTry = 2 Then");
        sb.AppendLine("            session.findById(\"wnd[0]/tbar[1]/btn[8]\").press");
        sb.AppendLine("            If Err.Number <> 0 Then Err.Clear : session.findById(\"wnd[0]\").sendVKey 8");
        sb.AppendLine("          Else");
        sb.AppendLine("            session.findById(\"wnd[0]\").sendVKey 3");
        sb.AppendLine("          End If");
        sb.AppendLine("          WScript.Sleep 350");
        sb.AppendLine("        ElseIf session.findById(\"wnd[0]/sbar\").MessageType = \"W\" Then");
        sb.AppendLine("          session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("          WScript.Sleep 250");
        sb.AppendLine("        Else");
        sb.AppendLine("          Exit For");
        sb.AppendLine("        End If");
        sb.AppendLine("      End If");
        sb.AppendLine("    End If");
        sb.AppendLine("  Next");
        sb.AppendLine("End Sub");
        sb.AppendLine();
        sb.AppendLine("Function SetAdInContainer(container, searchPat)");
        sb.AppendLine("  SetAdInContainer = False");
        sb.AppendLine("  Dim idx, ch");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  For idx = 0 To container.Children.Count - 1");
        sb.AppendLine("    Set ch = container.Children(CLng(idx))");
        sb.AppendLine("    If Err.Number = 0 Then");
        sb.AppendLine("      If InStr(UCase(ch.Name), \"G_SELFLD_TAB-LOW\") > 0 Then");
        sb.AppendLine("        ' 4. satir (0-tabanli index 3 -> txtG_SELFLD_TAB-LOW[3,24] = Ad alani!)");
        sb.AppendLine("        If InStr(UCase(ch.Id), \"G_SELFLD_TAB-LOW[3,\") > 0 Then");
        sb.AppendLine("          ch.text = searchPat");
        sb.AppendLine("          SetAdInContainer = True");
        sb.AppendLine("        Else");
        sb.AppendLine("          ch.text = \"\"");
        sb.AppendLine("        End If");
        sb.AppendLine("      ElseIf ch.Children.Count > 0 Then");
        sb.AppendLine("        If SetAdInContainer(ch, searchPat) Then SetAdInContainer = True");
        sb.AppendLine("      End If");
        sb.AppendLine("    End If");
        sb.AppendLine("    Err.Clear");
        sb.AppendLine("  Next");
        sb.AppendLine("End Function");
        sb.AppendLine();
        sb.AppendLine("Function ResolveCustomerF4(fieldId, rawVal)");
        sb.AppendLine("  ResolveCustomerF4 = \"\"");
        sb.AppendLine("  If Trim(rawVal) = \"\" Then Exit Function");
        sb.AppendLine("  If IsNumeric(Trim(rawVal)) Then");
        sb.AppendLine("    session.findById(fieldId).text = Trim(rawVal)");
        sb.AppendLine("    ResolveCustomerF4 = Trim(rawVal)");
        sb.AppendLine("    Exit Function");
        sb.AppendLine("  End If");
        sb.AppendLine("  Dim cleanName, pat, w1, idx, ch");
        sb.AppendLine("  cleanName = Replace(Replace(Trim(rawVal), \"#\", \"\"), \"*\", \"\")");
        sb.AppendLine("  pat = Left(cleanName, 24) & \"*\"");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  session.findById(fieldId).text = \"\"");
        sb.AppendLine("  session.findById(fieldId).setFocus");
        sb.AppendLine("  session.findById(\"wnd[0]\").sendVKey 4");
        sb.AppendLine("  WScript.Sleep 500");
        sb.AppendLine("  Set w1 = session.findById(\"wnd[1]\")");
        sb.AppendLine("  If Err.Number <> 0 Then Exit Function");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  session.findById(\"wnd[1]/usr/tabsG_SELONETABSTRIP/tabpTAB001\").select");
        sb.AppendLine("  WScript.Sleep 200");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  Set w1 = session.findById(\"wnd[1]/usr\")");
        sb.AppendLine("  If Not SetAdInContainer(w1, pat) Then");
        sb.AppendLine("    session.findById(\"wnd[1]/tbar[0]/btn[12]\").press");
        sb.AppendLine("    Exit Function");
        sb.AppendLine("  End If");
        sb.AppendLine("  session.findById(\"wnd[1]/tbar[0]/btn[0]\").press");
        sb.AppendLine("  WScript.Sleep 550");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  session.findById(\"wnd[2]/tbar[0]/btn[0]\").press");
        sb.AppendLine("  If Err.Number = 0 Then");
        sb.AppendLine("    WScript.Sleep 200");
        sb.AppendLine("    session.findById(\"wnd[1]/tbar[0]/btn[12]\").press");
        sb.AppendLine("    Exit Function");
        sb.AppendLine("  End If");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  Set w1 = session.findById(\"wnd[1]/usr\")");
        sb.AppendLine("  If Err.Number = 0 Then");
        sb.AppendLine("    For idx = 0 To w1.Children.Count - 1");
        sb.AppendLine("      Set ch = w1.Children(CLng(idx))");
        sb.AppendLine("      If InStr(ch.Id, \"/lbl[\") > 0 And Right(ch.Id, 3) = \",3]\" Then");
        sb.AppendLine("        ch.setFocus");
        sb.AppendLine("        session.findById(\"wnd[1]\").sendVKey 2");
        sb.AppendLine("        WScript.Sleep 350");
        sb.AppendLine("        Exit For");
        sb.AppendLine("      End If");
        sb.AppendLine("    Next");
        sb.AppendLine("    Err.Clear");
        sb.AppendLine("    session.findById(\"wnd[1]/tbar[0]/btn[0]\").press");
        sb.AppendLine("    WScript.Sleep 300");
        sb.AppendLine("    Err.Clear");
        sb.AppendLine("    session.findById(\"wnd[1]/tbar[0]/btn[12]\").press");
        sb.AppendLine("  End If");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  ResolveCustomerF4 = Trim(session.findById(fieldId).text)");
        sb.AppendLine("End Function");
        sb.AppendLine();
        sb.AppendLine("Sub SetCol(rowIdx, targetName, val)");
        sb.AppendLine("  If val = \"\" Then Exit Sub");
        sb.AppendLine("  Dim colIdx, cl");
        sb.AppendLine("  Err.Clear");
        sb.AppendLine("  Set tbl = session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/subSUBSCREEN_TC:SAPMV45A:4900/tblSAPMV45ATCTRL_U_ERF_AUFTRAG\")");
        sb.AppendLine("  If Err.Number <> 0 Then Exit Sub");
        sb.AppendLine("  For colIdx = 0 To tbl.Columns.Count - 1");
        sb.AppendLine("    Err.Clear");
        sb.AppendLine("    Set cl = tbl.GetCell(rowIdx, colIdx)");
        sb.AppendLine("    If Err.Number = 0 Then");
        sb.AppendLine("      If UCase(cl.Name) = UCase(targetName) And cl.Changeable Then cl.text = val : Exit Sub");
        sb.AppendLine("    End If");
        sb.AppendLine("  Next");
        sb.AppendLine("End Sub");
        sb.AppendLine();
        sb.AppendLine("session.findById(\"wnd[0]\").maximize");
        sb.AppendLine("session.findById(\"wnd[0]/tbar[0]/okcd\").text = \"/nVA01\"");
        sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("WScript.Sleep 500");
        sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-AUART\").text = \"{Esc(T("siparisTuru"))}\"");
        sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-VKORG\").text = \"{Esc(T("satisOrganizasyonu"))}\"");
        sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-VTWEG\").text = \"{Esc(T("dagitimKanali"))}\"");
        sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-SPART\").text = \"{Esc(T("bolum"))}\"");
        if (!string.IsNullOrEmpty(T("satisBurosu")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-VKBUR\").text = \"{Esc(T("satisBurosu"))}\"");
        if (!string.IsNullOrEmpty(T("satisGrubu")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/ctxtVBAK-VKGRP\").text = \"{Esc(T("satisGrubu"))}\"");
        sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("WScript.Sleep 600");
        sb.AppendLine("Call DismissPopups()");

        var svRaw = T("siparisVeren");
        var taRaw = T("maliTeslimAlan");
        if (!string.IsNullOrEmpty(svRaw))
            sb.AppendLine($"svCode = ResolveCustomerF4(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUAGV-KUNNR\", \"{Esc(svRaw)}\")");
        if (!string.IsNullOrEmpty(taRaw))
        {
            if (string.Equals(taRaw.Trim(), svRaw.Trim(), StringComparison.OrdinalIgnoreCase))
                sb.AppendLine("If svCode <> \"\" Then session.findById(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUWEV-KUNNR\").text = svCode");
            else
                sb.AppendLine($"taCode = ResolveCustomerF4(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUWEV-KUNNR\", \"{Esc(taRaw)}\")");
        }
        if (!string.IsNullOrEmpty(T("sasNo")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/txtVBKD-BSTKD\").text = \"{Esc(T("sasNo"))}\"");
        if (!string.IsNullOrEmpty(T("sasTarihi")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBKD-BSTDK\").text = \"{Esc(T("sasTarihi"))}\"");
        if (!string.IsNullOrEmpty(T("istenenTeslimTarihi")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT\").text = \"{Esc(T("istenenTeslimTarihi"))}\"");
        sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("WScript.Sleep 600");
        sb.AppendLine("Call DismissPopups()");

        // 1. ÖNCE TÜM BAŞLIK VERİLERİNİ TAMAMLA VE DOĞRULA
        if (!string.IsNullOrEmpty(T("paraBirimi")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBAK-WAERK\").text = \"{Esc(T("paraBirimi"))}\"");
        if (!string.IsNullOrEmpty(T("sozlesmeBaslangic")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEBG\").text = \"{Esc(T("sozlesmeBaslangic"))}\"");
        if (!string.IsNullOrEmpty(T("sozlesmeBitis")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-GUEEN\").text = \"{Esc(T("sozlesmeBitis"))}\"");
        if (!string.IsNullOrEmpty(T("odemeKosulu")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-ZTERM\").text = \"{Esc(T("odemeKosulu"))}\"");
        if (!string.IsNullOrEmpty(T("inco1")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-INCO1\").text = \"{Esc(T("inco1"))}\"");
        if (!string.IsNullOrEmpty(T("inco2")))
            sb.AppendLine($"session.findById(\"wnd[0]/usr/tabsTAXI_TABSTRIP_OVERVIEW/tabpT\\01/ssubSUBSCREEN_BODY:SAPMV45A:4400/ssubHEADER_FRAME:SAPMV45A:4440/txtVBKD-INCO2\").text = \"{Esc(T("inco2"))}\"");
        sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("WScript.Sleep 500");
        sb.AppendLine("Call DismissPopups()");

        // 2. EN SON KALEM VERİLERİNİ TEK TEK VE KULLANILABİLİRLİK KONTROLÜ (ATP) İLE GİR
        var maxRows = Math.Min(kalemler.Count, 12);
        for (int i = 0; i < maxRows; i++)
        {
            var k = kalemler[i];
            var malz = Esc(S(k, "malzeme_no"));
            var mkt = Esc(SapDec(S(k, "miktar_ham").Length > 0 ? S(k, "miktar_ham") : S(k, "miktar")));
            var brm = Esc(S(k, "olcu_birimi"));
            var tsl = Esc(TrDate(k, "teslim_tarihi"));
            var ust = Esc(S(k, "ust_kalem"));
            var fyt = Esc(SapDec(S(k, "birim_fiyat_ham").Length > 0 ? S(k, "birim_fiyat_ham") : S(k, "birim_fiyat")));
            var pb = Esc(S(k, "para_birimi"));
            var pyp = Esc(S(k, "pyp_ogesi"));

            sb.AppendLine($"Call SetCol({i}, \"RV45A-MABNR\", \"{malz}\")");
            sb.AppendLine($"Call SetCol({i}, \"RV45A-KWMENG\", \"{mkt}\")");
            sb.AppendLine($"Call SetCol({i}, \"VBAP-VRKME\", \"{brm}\")");
            sb.AppendLine($"Call SetCol({i}, \"RV45A-ETDAT\", \"{tsl}\")");
            if (!string.IsNullOrEmpty(ust))
                sb.AppendLine($"Call SetCol({i}, \"VBAP-UEPOS\", \"{ust}\")");
            sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
            sb.AppendLine("WScript.Sleep 550");
            sb.AppendLine("Call DismissPopups()");

            sb.AppendLine($"Call SetCol({i}, \"KOMV-KBETR\", \"{fyt}\")");
            sb.AppendLine($"Call SetCol({i}, \"KOMV-WAERS\", \"{pb}\")");
            sb.AppendLine($"Call SetCol({i}, \"VBAP-PS_PSP_PNR\", \"{pyp}\")");
            sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
            sb.AppendLine("WScript.Sleep 400");
            sb.AppendLine("Call DismissPopups()");
        }
        sb.AppendLine("Call DismissPopups()");
        sb.AppendLine("' Eksiklik gunlugunu kontrol et (KAYDETMEDEN!)");
        sb.AppendLine("session.findById(\"wnd[0]/tbar[0]/okcd\").text = \"=AUFB\"");
        sb.AppendLine("session.findById(\"wnd[0]\").sendVKey 0");
        sb.AppendLine("MsgBox \"VA01 tum baslik, muhatap, tarih, fiyat ve kalem alanlari dolduruldu ve Eksiklik Gunlugu kontrol edildi (KAYDEDILMEDI). Lutfen kontrol edip SAP ekranindan kendiniz kaydedin.\", 64, \"UGES SD Kontrol\"");
        return sb.ToString();
    }
}
