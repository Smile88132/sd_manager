using System.Text;
using System.Text.Json;
using Dapper;
using Npgsql;
using SdKontrol.API.Data;
using SdKontrol.API.Services;

// UGES SD Kontrol — UGESUD Kokpit'ten bağımsız çalışan, aynı veritabanında "sd" şemasını kullanan API.

var exeWebRoot = Path.Combine(AppContext.BaseDirectory, "wwwroot");
var builder = Directory.Exists(exeWebRoot)
    ? WebApplication.CreateBuilder(new WebApplicationOptions { Args = args, ContentRootPath = AppContext.BaseDirectory, WebRootPath = exeWebRoot })
    : WebApplication.CreateBuilder(args);

var envCfg = new EnvConfig(builder.Environment);
// Ana uygulama (UI + API), 1. LLM Suite SD Analiz MCP portu (örn. 5001) ve 2. VA01 Kod Düzeltme MCP portu (+1 -> örn. 5002)
var dinlenenUrller = new[]
{
    $"http://0.0.0.0:{envCfg.BackendPort}",
    $"http://0.0.0.0:{envCfg.McpPort}",
    $"http://0.0.0.0:{envCfg.Va01McpPort}"
}.Distinct().ToArray();
builder.WebHost.UseUrls(dinlenenUrller);

builder.Services.AddSingleton(envCfg);
builder.Services.AddSingleton<SdImportService>();
builder.Services.AddSingleton<SdVa01Service>();
builder.Services.AddSingleton<SdMcpServer>();
builder.Services.AddSingleton<SdVa01McpServer>();
builder.Services.AddSingleton<LlmSuiteService>();
builder.Services.AddHttpClient<SdAiService>()
    .ConfigurePrimaryHttpMessageHandler(() =>
    {
        var handler = new HttpClientHandler
        {
            UseProxy = true,
            DefaultProxyCredentials = System.Net.CredentialCache.DefaultCredentials
        };
        if (!envCfg.LlmSuiteSslDogrula)
            handler.ServerCertificateCustomValidationCallback = HttpClientHandler.DangerousAcceptAnyServerCertificateValidator;
        return handler;
    });

var frontendOrigin = $"http://localhost:{envCfg.FrontendPort}";
builder.Services.AddCors(o => o.AddDefaultPolicy(p => p
    .SetIsOriginAllowed(_ => true)
    .AllowAnyHeader()
    .AllowAnyMethod()));
builder.Services.AddEndpointsApiExplorer();
builder.Services.AddSwaggerGen();

var app = builder.Build();
var cs = envCfg.ConnectionString;

await SchemaInitializer.EnsureAsync(cs, app.Logger);

// ---- 1. MCP PORTU (SD Veri & Analiz MCP, örn. 5001 / 5101) ----
var mcpServer = app.Services.GetRequiredService<SdMcpServer>();
var mcpPort = envCfg.McpPort;
app.MapWhen(ctx => ctx.Connection.LocalPort == mcpPort, branch => branch.Run(mcpServer.DispatchAsync));

// ---- 2. MCP PORTU (VA01 Eksiklik Günlüğü & Kod Betiği Düzeltme MCP, MCP_PORT + 1 -> örn. 5002 / 5102) ----
var va01McpServer = app.Services.GetRequiredService<SdVa01McpServer>();
var va01McpPort = envCfg.Va01McpPort;
if (va01McpPort != mcpPort && va01McpPort != envCfg.BackendPort)
{
    app.MapWhen(ctx => ctx.Connection.LocalPort == va01McpPort, branch => branch.Run(va01McpServer.DispatchAsync));
}

app.UseCors();
app.UseDefaultFiles();
app.UseStaticFiles();
app.UseSwagger();
app.UseSwaggerUI();

NpgsqlConnection Db() => new(cs);

static IDictionary<string, object?> ToDict(dynamic row) =>
    (IDictionary<string, object?>)row;

async Task<(IDictionary<string, object?>? talep, List<IDictionary<string, object?>> kalemler, dynamic? onay)> GetTalepTamAsync(NpgsqlConnection c, long surecNo)
{
    var tRow = await c.QueryFirstOrDefaultAsync("SELECT *, ham_veri::text AS ham_veri FROM sd.talep WHERE surec_no = @surecNo", new { surecNo });
    var kRows = await c.QueryAsync("SELECT *, ham_veri::text AS ham_veri FROM sd.talep_kalem WHERE surec_no = @surecNo ORDER BY kalem_no, id", new { surecNo });
    var oRow = await c.QueryFirstOrDefaultAsync("SELECT *, onaylanan_uyarilar::text AS onaylanan_uyarilar, va01_override::text AS va01_override FROM sd.talep_onay WHERE surec_no = @surecNo", new { surecNo });
    return (tRow != null ? ToDict(tRow) : null, kRows.Select(r => ToDict(r)).ToList(), oRow);
}

static Va01OverrideDto? ParseOverride(string? json)
{
    if (string.IsNullOrWhiteSpace(json)) return null;
    try { return JsonSerializer.Deserialize<Va01OverrideDto>(json, new JsonSerializerOptions { PropertyNameCaseInsensitive = true }); }
    catch { return null; }
}

var api = app.MapGroup("/api");

// ---- Ortam ve Sağlık Kontrolü ----
api.MapGet("/health", async () =>
{
    await using var c = Db();
    var talep = await c.ExecuteScalarAsync<int>("SELECT COUNT(*) FROM sd.talep");
    var kalem = await c.ExecuteScalarAsync<int>("SELECT COUNT(*) FROM sd.talep_kalem");
    return Results.Ok(new
    {
        durum = "OK",
        envDosyasi = envCfg.EnvFilePath,
        envOkundu = File.Exists(envCfg.EnvFilePath),
        veritabani = envCfg.DbName,
        dbHost = $"{envCfg.DbHost}:{envCfg.DbPort}",
        sema = envCfg.DbSchema,
        talep,
        kalem,
        veriKlasoru = envCfg.VeriKlasoru,
        pythonExe = envCfg.PythonExe,
        pythonMevcut = File.Exists(envCfg.PythonExe),
        sapGuiMevcut = File.Exists(envCfg.SapLogonPath),
        sapBaglanti = envCfg.SapConnection,
        mcpPort = envCfg.McpPort,
        va01McpPort = envCfg.Va01McpPort,
        llmSuiteHazir = !string.IsNullOrWhiteSpace(envCfg.LlmSuiteFlowId) && !string.IsNullOrWhiteSpace(envCfg.LlmSuiteApiKey),
        va01FlowHazir = !string.IsNullOrWhiteSpace(envCfg.Va01FlowId) && !string.IsNullOrWhiteSpace(envCfg.Va01FlowApiKey)
    });
});

// ---- ASELSAN LLM Suite Flow (1. Analiz + 2. VA01 Betik Onarımı) + Çift MCP Ayar / Durum ----
static string Maskele(string? s) => string.IsNullOrWhiteSpace(s) ? "" : s.Length <= 8 ? "••••" : $"{s[..4]}••••{s[^4..]}";

api.MapGet("/llmsuite/durum", (SdMcpServer mcp, SdVa01McpServer va01Mcp) => Results.Ok(new
{
    llmSuite = new
    {
        baseUrl = envCfg.LlmSuiteBaseUrl,
        flowId = envCfg.LlmSuiteFlowId,
        apiKeyMaskeli = Maskele(envCfg.LlmSuiteApiKey),
        apiKeyVar = !string.IsNullOrWhiteSpace(envCfg.LlmSuiteApiKey),
        timeoutSec = envCfg.LlmSuiteTimeoutSec,
        chatInputId = envCfg.LlmSuiteChatInputId,
        sslDogrula = envCfg.LlmSuiteSslDogrula
    },
    va01Flow = new
    {
        baseUrl = envCfg.Va01FlowBaseUrl,
        flowId = envCfg.Va01FlowId,
        apiKeyMaskeli = Maskele(envCfg.Va01FlowApiKey),
        apiKeyVar = !string.IsNullOrWhiteSpace(envCfg.Va01FlowApiKey),
        timeoutSec = envCfg.Va01FlowTimeoutSec,
        chatInputId = envCfg.Va01FlowChatInputId,
        otoDuzeltAktif = envCfg.Va01OtoDuzeltAktif,
        otoDuzeltMaxDeneme = envCfg.Va01OtoDuzeltMaxDeneme
    },
    direktAi = new
    {
        apiUrl = envCfg.AiApiUrl,
        model = envCfg.AiModel,
        apiKeyMaskeli = Maskele(envCfg.AiApiKey),
        apiKeyVar = !string.IsNullOrWhiteSpace(envCfg.AiApiKey)
    },
    portlar = new
    {
        backendPort = envCfg.BackendPort,
        mcpPort = envCfg.McpPort,
        va01McpPort = envCfg.Va01McpPort
    },
    mcp = mcp.BaglantiBilgisi(),
    va01Mcp = va01Mcp.BaglantiBilgisi()
}));

api.MapPost("/llmsuite/ayarlar", (LlmSuiteAyarDto dto) =>
{
    void SetIf(string key, string? val, bool gizli = false)
    {
        if (val == null) return;
        if (gizli && val.Contains('•')) return; // maskeli değer geri gönderildiyse değiştirme
        envCfg.Set(key, val);
    }
    SetIf("LLMSUITE_BASE_URL", dto.BaseUrl);
    SetIf("LLMSUITE_FLOW_ID", dto.FlowId);
    SetIf("LLMSUITE_API_KEY", dto.ApiKey, gizli: true);
    if (dto.TimeoutSec is > 0) envCfg.Set("LLMSUITE_TIMEOUT_SEC", dto.TimeoutSec.Value.ToString());
    SetIf("LLMSUITE_CHAT_INPUT_ID", dto.ChatInputId);
    if (dto.SslDogrula.HasValue) envCfg.Set("LLMSUITE_SSL_DOGRULA", dto.SslDogrula.Value ? "true" : "false");

    // 2. VA01 Kod Düzeltme Flow Ayarları (Farklı Flow ID & Farklı API Key)
    SetIf("VA01_FLOW_BASE_URL", dto.Va01FlowBaseUrl);
    SetIf("VA01_FLOW_ID", dto.Va01FlowId);
    SetIf("VA01_FLOW_API_KEY", dto.Va01FlowApiKey, gizli: true);
    if (dto.Va01FlowTimeoutSec is > 0) envCfg.Set("VA01_FLOW_TIMEOUT_SEC", dto.Va01FlowTimeoutSec.Value.ToString());
    SetIf("VA01_FLOW_CHAT_INPUT_ID", dto.Va01FlowChatInputId);
    if (dto.Va01OtoDuzeltAktif.HasValue) envCfg.Set("VA01_OTO_DUZELT_AKTIF", dto.Va01OtoDuzeltAktif.Value ? "true" : "false");
    if (dto.Va01OtoDuzeltMaxDeneme is >= 1 and <= 5) envCfg.Set("VA01_OTO_DUZELT_MAX_DENEME", dto.Va01OtoDuzeltMaxDeneme.Value.ToString());

    // MCP Portları (+1 kuralı)
    if (dto.McpPort is > 1000 and < 65535)
    {
        envCfg.Set("MCP_PORT", dto.McpPort.Value.ToString());
        if (dto.Va01McpPort is null or <= 0)
            envCfg.Set("VA01_MCP_PORT", (dto.McpPort.Value + 1).ToString());
    }
    if (dto.Va01McpPort is > 1000 and < 65535)
        envCfg.Set("VA01_MCP_PORT", dto.Va01McpPort.Value.ToString());

    SetIf("AI_API_URL", dto.AiApiUrl);
    SetIf("AI_API_KEY", dto.AiApiKey, gizli: true);
    SetIf("AI_MODEL", dto.AiModel);
    SetIf("MCP_PUBLIC_URL", dto.McpPublicUrl);
    SetIf("VA01_MCP_PUBLIC_URL", dto.Va01McpPublicUrl);
    if (!string.IsNullOrWhiteSpace(dto.AiApiUrl) && string.IsNullOrWhiteSpace(envCfg.AiProvider)) envCfg.Set("AI_PROVIDER", "ASELSAN AI");
    return Results.Ok(new { mesaj = "Ayarlar SD/.env dosyasına kaydedildi. (Port değişikliği yaptıysanız start.bat'ı yeniden başlatın.)" });
});

api.MapPost("/llmsuite/test", async (LlmSuiteService llm, CancellationToken ct) =>
{
    var r = await llm.CalistirAsync(
        "Bağlantı testi: Kısaca 'LLM Suite bağlantısı başarılı' yaz ve erişebildiğin MCP araçlarının adlarını madde madde listele.",
        null, ct, timeoutSec: Math.Min(envCfg.LlmSuiteTimeoutSec, 180));
    return r.Ok ? Results.Ok(r) : Results.BadRequest(new { hata = r.Hata, ham = r.HamYanit });
});

api.MapPost("/va01-flow/test", async (LlmSuiteService llm, CancellationToken ct) =>
{
    if (!llm.Va01FlowYapilandirildi)
        return Results.BadRequest(new { hata = "2. VA01 Kod Düzeltme Akışı (VA01_FLOW_ID / VA01_FLOW_API_KEY) henüz girilmemiş." });

    var r = await llm.CalistirAsync(
        "Bağlantı testi: Sadece geçerli bir ```python ... ``` kod bloğu içinde `# VA01_FLOW_BAGLANTI_BASARILI` yorumu ve `print('OK')` içeren 3 satırlık bir örnek Python betiği döndür.",
        null, ct,
        baseUrl: envCfg.Va01FlowBaseUrl,
        flowId: envCfg.Va01FlowId,
        apiKey: envCfg.Va01FlowApiKey,
        timeoutSec: Math.Min(envCfg.Va01FlowTimeoutSec, 180),
        chatInputId: envCfg.Va01FlowChatInputId);
    if (!r.Ok) return Results.BadRequest(new { hata = r.Hata, ham = r.HamYanit });
    var cikarilanKod = LlmSuiteService.CikarPythonBetigi(r.Yanit);
    return Results.Ok(new { r.Ok, r.Yanit, cikarilanKod, r.Model, r.SureMs, r.SessionId });
});

api.MapGet("/llm/modeller", async (string? apiUrl, string? apiKey, LlmSuiteService llm, CancellationToken ct) =>
{
    var url = string.IsNullOrWhiteSpace(apiUrl) ? envCfg.AiApiUrl : apiUrl;
    var key = string.IsNullOrWhiteSpace(apiKey) || apiKey.Contains('•') ? envCfg.AiApiKey : apiKey;
    if (string.IsNullOrWhiteSpace(url)) return Results.BadRequest(new { hata = "AI API URL boş (örn: https://api.aselixai.aselsan.com.tr/v1)." });
    var (modeller, hata) = await llm.ModelleriGetirAsync(url, key, ct);
    return hata == null ? Results.Ok(new { modeller }) : Results.BadRequest(new { hata });
});

api.MapGet("/mcp/araclar", async (SdMcpServer mcp, CancellationToken ct) =>
{
    var r = await mcp.IsleAsync(new System.Text.Json.Nodes.JsonObject { ["jsonrpc"] = "2.0", ["id"] = 1, ["method"] = "tools/list" }, ct);
    return Results.Content(r?.ToJsonString() ?? "{}", "application/json");
});

api.MapPost("/mcp/arac-dene", async (McpAracDeneDto dto, SdMcpServer mcp, CancellationToken ct) =>
{
    var args = System.Text.Json.Nodes.JsonNode.Parse(string.IsNullOrWhiteSpace(dto.ArgumentsJson) ? "{}" : dto.ArgumentsJson) as System.Text.Json.Nodes.JsonObject ?? new();
    var r = await mcp.IsleAsync(new System.Text.Json.Nodes.JsonObject
    {
        ["jsonrpc"] = "2.0", ["id"] = 1, ["method"] = "tools/call",
        ["params"] = new System.Text.Json.Nodes.JsonObject { ["name"] = dto.Name, ["arguments"] = args }
    }, ct);
    var text = r?["result"]?["content"]?[0]?["text"]?.GetValue<string>() ?? r?.ToJsonString();
    return Results.Ok(new { metin = text });
});

api.MapGet("/va01-mcp/araclar", async (SdVa01McpServer va01Mcp, CancellationToken ct) =>
{
    var r = await va01Mcp.IsleAsync(new System.Text.Json.Nodes.JsonObject { ["jsonrpc"] = "2.0", ["id"] = 1, ["method"] = "tools/list" }, ct);
    return Results.Content(r?.ToJsonString() ?? "{}", "application/json");
});

api.MapPost("/va01-mcp/arac-dene", async (McpAracDeneDto dto, SdVa01McpServer va01Mcp, CancellationToken ct) =>
{
    var args = System.Text.Json.Nodes.JsonNode.Parse(string.IsNullOrWhiteSpace(dto.ArgumentsJson) ? "{}" : dto.ArgumentsJson) as System.Text.Json.Nodes.JsonObject ?? new();
    var r = await va01Mcp.IsleAsync(new System.Text.Json.Nodes.JsonObject
    {
        ["jsonrpc"] = "2.0", ["id"] = 1, ["method"] = "tools/call",
        ["params"] = new System.Text.Json.Nodes.JsonObject { ["name"] = dto.Name, ["arguments"] = args }
    }, ct);
    var text = r?["result"]?["content"]?[0]?["text"]?.GetValue<string>() ?? r?.ToJsonString();
    return Results.Ok(new { metin = text });
});

api.MapGet("/va01/betik", (SdVa01Service va01) => Results.Ok(va01.AktifBetikBilgisi()));

api.MapPost("/va01/betik/sifirla", async (SdVa01Service va01) =>
{
    var (ok, mesaj) = await va01.FabrikaAyarinaDonAsync();
    return ok ? Results.Ok(new { ok, mesaj }) : Results.BadRequest(new { hata = mesaj });
});

// ---- LLM Suite: SD Süreci için MCP destekli yorum üret ve ekrana getir ----
api.MapPost("/talepler/{surecNo:long}/llmsuite-analiz", async (long surecNo, LlmSuiteAnalizDto dto, LlmSuiteService llm, SdMcpServer mcp, CancellationToken ct) =>
{
    await using var c = Db();
    var var_ = await c.ExecuteScalarAsync<int>("SELECT COUNT(*) FROM sd.talep WHERE surec_no = @surecNo", new { surecNo })
             + await c.ExecuteScalarAsync<int>("SELECT COUNT(*) FROM sd.talep_kalem WHERE surec_no = @surecNo", new { surecNo });
    if (var_ == 0) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var mesaj = string.IsNullOrWhiteSpace(dto.OzelPrompt)
        ? LlmSuiteService.VarsayilanPrompt(surecNo, dto.EkTalimat, dto.KurallariDahilEt)
        : dto.OzelPrompt.Replace("{surec_no}", surecNo.ToString());

    if (dto.VeriyiEkle)
        mesaj += "\n\n---\n[MCP erişimi yoksa kullanılacak SD VERİSİ (DataFrame)]\n" + await mcp.SatirIciVeriAsync(surecNo, dto.KurallariDahilEt);

    var r = await llm.CalistirAsync(mesaj, $"uges-sd-{surecNo}-{DateTime.Now:yyyyMMddHHmmss}", ct);
    if (!r.Ok || string.IsNullOrWhiteSpace(r.Yanit))
        return Results.BadRequest(new { hata = r.Hata ?? "LLM Suite boş yanıt döndürdü.", ham = r.HamYanit, sureMs = r.SureMs });

    var model = $"ASELSAN LLM Suite Flow{(string.IsNullOrWhiteSpace(r.Model) ? "" : $" / {r.Model}")}";
    var logBaslik = dto.KurallariDahilEt ? "LLM Suite (MCP + Kural Setli)" : "LLM Suite (MCP — Bağımsız Yorum)";
    await c.ExecuteAsync(
        "INSERT INTO sd.ai_analiz_log (surec_no, analiz_turu, baslik, sonuc_metni, model_bilgisi) VALUES (@surecNo, 'llmsuite', @baslik, @yanit, @model)",
        new { surecNo, baslik = logBaslik, yanit = r.Yanit.Trim(), model });
    return Results.Ok(new { yanit = r.Yanit.Trim(), model, sureMs = r.SureMs, sessionId = r.SessionId, baslik = logBaslik });
});

// ---- İçe Aktarma ----
api.MapPost("/import/klasor", async (SdImportService svc) =>
{
    try { return Results.Ok(await svc.KlasordenAktarAsync(envCfg.VeriKlasoru)); }
    catch (Exception ex) { return Results.BadRequest(new { hata = ex.Message }); }
});

api.MapPost("/import/yukle", async (HttpRequest req, SdImportService svc) =>
{
    if (!req.HasFormContentType) return Results.BadRequest(new { hata = "multipart/form-data bekleniyor." });
    var form = await req.ReadFormAsync();
    if (form.Files.Count == 0) return Results.BadRequest(new { hata = "En az bir .xlsx dosyası seçin." });
    var akislar = new List<(Stream, string)>();
    try
    {
        foreach (var f in form.Files)
        {
            var ms = new MemoryStream();
            await f.CopyToAsync(ms);
            ms.Position = 0;
            akislar.Add((ms, f.FileName));
        }
        return Results.Ok(await svc.AktarAsync(akislar));
    }
    catch (Exception ex) { return Results.BadRequest(new { hata = ex.Message }); }
    finally { foreach (var (s, _) in akislar) s.Dispose(); }
}).DisableAntiforgery();

api.MapGet("/import/gecmis", async () =>
{
    await using var c = Db();
    var rows = await c.QueryAsync("SELECT id, baslangic, bitis, talep_dosya, kalem_dosya, talep_sayisi, kalem_sayisi, durum, mesaj, uyarilar::text AS uyarilar FROM sd.import_log ORDER BY id DESC LIMIT 20");
    return Results.Ok(rows);
});

// ---- Talepler + Kural Motoru + Özet ----
api.MapGet("/talepler", async (string? ara, string? durum, string? kontrolDurumu) =>
{
    await using var c = Db();
    var a = string.IsNullOrWhiteSpace(ara) ? null : ara.Trim();
    var dFiltre = string.IsNullOrWhiteSpace(durum) ? null : durum.Trim();

    var talepler = (await c.QueryAsync(@"
        SELECT * FROM sd.talep t
        WHERE (CAST(@durum AS text) IS NULL OR t.akis_durumu = CAST(@durum AS text))
          AND (CAST(@ara AS text) IS NULL OR t.belge_no ILIKE CAST(@like AS text) OR t.sd_belge_no ILIKE CAST(@like AS text)
               OR CAST(t.surec_no AS TEXT) ILIKE CAST(@like AS text)
               OR t.talep_eden_ad_soyad ILIKE CAST(@like AS text) OR t.crm_teklif_no ILIKE CAST(@like AS text)
               OR t.siparis_veren ILIKE CAST(@like AS text) OR t.sozlesme_adi ILIKE CAST(@like AS text)
               OR EXISTS (SELECT 1 FROM sd.talep_kalem k2 WHERE k2.surec_no = t.surec_no AND k2.malzeme_no ILIKE CAST(@like AS text)))
        ORDER BY t.belge_tarihi DESC NULLS LAST",
        new { ara = a, like = a == null ? null : $"%{a}%", durum = dFiltre })).ToList();

    var kalemler = (await c.QueryAsync("SELECT * FROM sd.talep_kalem ORDER BY surec_no, kalem_no, id")).ToList();
    var onaylar = (await c.QueryAsync("SELECT * FROM sd.talep_onay")).ToDictionary(x => (long)x.surec_no, x => x);
    var aiSayilari = (await c.QueryAsync("SELECT surec_no, COUNT(*)::int AS adet FROM sd.ai_analiz_log GROUP BY surec_no"))
        .ToDictionary(x => (long)x.surec_no, x => (int)x.adet);

    var kalemGrup = kalemler
        .GroupBy(k => (long)k.surec_no)
        .ToDictionary(g => g.Key, g => g.Select(r => ToDict(r)).ToList());

    var liste = new List<object>();
    int topEngel = 0, topUyari = 0, topOnayli = 0, topHazir = 0;

    foreach (var t in talepler)
    {
        long sno = (long)t.surec_no;
        kalemGrup.TryGetValue(sno, out var kList);
        kList ??= new List<IDictionary<string, object?>>();
        onaylar.TryGetValue(sno, out var onay);
        string? onayDurum = onay?.onay_durumu;

        var kontrol = SdRuleEngine.Degerlendir(ToDict(t), kList, onayDurum);
        switch (kontrol.GenelDurum)
        {
            case "ENGEL": topEngel++; break;
            case "UYARI": topUyari++; break;
            case "ONAYLI": topOnayli++; break;
            case "HAZIR": topHazir++; break;
        }

        if (!string.IsNullOrWhiteSpace(kontrolDurumu) && !string.Equals(kontrol.GenelDurum, kontrolDurumu, StringComparison.OrdinalIgnoreCase))
            continue;

        decimal kalemToplam = 0m;
        string? pb = null;
        foreach (var kd in kList)
        {
            var m = kd.TryGetValue("miktar", out var mv) && mv is decimal md ? md : 0m;
            var f = kd.TryGetValue("birim_fiyat", out var fv) && fv is decimal fd ? fd : 0m;
            kalemToplam += m * f;
            if (pb == null && kd.TryGetValue("para_birimi", out var pv) && pv != null) pb = pv.ToString();
        }

        liste.Add(new
        {
            surec_no = sno,
            belge_no = (string?)t.belge_no,
            belge_tarihi = (DateTime?)t.belge_tarihi,
            sd_belge_no = (string?)t.sd_belge_no,
            siparis_turu = (string?)t.siparis_turu,
            crm_teklif_no = (string?)t.crm_teklif_no,
            aselsan_sozlesme_no = (string?)t.aselsan_sozlesme_no,
            sozlesme_adi = (string?)t.sozlesme_adi,
            siparis_veren = (string?)t.siparis_veren,
            mali_teslim_alan = (string?)t.mali_teslim_alan,
            sas_no = (string?)t.sas_no,
            talep_eden = (string?)(t.talep_eden_ad_soyad ?? t.ad_soyad),
            talep_eden_departman = (string?)t.talep_eden_departman,
            orijinal_sozlesme_tutari = (decimal?)t.orijinal_sozlesme_tutari,
            sozlesme_imza_tarihi = (DateTime?)t.sozlesme_imza_tarihi,
            akis_statu = (string?)t.akis_statu,
            akis_durumu = (string?)t.akis_durumu,
            kalem_sayisi = kList.Count,
            kalem_toplam_tutar = kList.Count > 0 ? (decimal?)kalemToplam : null,
            para_birimi = pb,
            kontrol_durumu = kontrol.GenelDurum,
            va01_acilabilir = kontrol.Va01Acilabilir,
            kirmizi_sayisi = kontrol.KirmiziSayisi,
            turuncu_sayisi = kontrol.TuruncuSayisi,
            sari_sayisi = kontrol.SariSayisi,
            onecikan_bulgu = kontrol.Bulgular.FirstOrDefault()?.Baslik,
            ai_yorum_sayisi = aiSayilari.TryGetValue(sno, out var aCnt) ? aCnt : 0,
            onay_durumu = onayDurum ?? "Bekliyor",
            va01_acildi_mi = (bool?)(onay?.va01_acildi_mi) ?? false,
            girilen_sd_no = (string?)onay?.girilen_sd_no
        });
    }

    return Results.Ok(new
    {
        sayilar = new { engel = topEngel, uyari = topUyari, onayli = topOnayli, hazir = topHazir, toplam = talepler.Count },
        kayitlar = liste
    });
});

api.MapGet("/ozet", async () =>
{
    await using var c = Db();
    var genel = await c.QueryFirstAsync(@"
        SELECT (SELECT COUNT(*) FROM sd.talep) AS talep_sayisi,
               (SELECT COUNT(*) FROM sd.talep_kalem) AS kalem_sayisi,
               (SELECT COUNT(*) FROM sd.talep t WHERE NOT EXISTS (SELECT 1 FROM sd.talep_kalem k WHERE k.surec_no = t.surec_no)) AS kalemsiz_talep,
               (SELECT COUNT(*) FROM sd.talep_onay WHERE onay_durumu IN ('Onaylandı','VA01 Açıldı')) AS onaylanan_talep,
               (SELECT MAX(bitis) FROM sd.import_log WHERE durum = 'Başarılı') AS son_aktarim");
    var akis = await c.QueryAsync("SELECT COALESCE(akis_durumu,'(boş)') AS ad, COUNT(*)::int AS adet FROM sd.talep GROUP BY 1 ORDER BY 2 DESC");
    var tur = await c.QueryAsync("SELECT COALESCE(siparis_turu,'(boş)') AS ad, COUNT(*)::int AS adet FROM sd.talep GROUP BY 1 ORDER BY 2 DESC");
    return Results.Ok(new { genel, akis, tur });
});

// ---- Tekil Talep Detayı + Kural Bulguları + VA01 Önizleme + AI Geçmişi ----
api.MapGet("/talepler/{surecNo:long}", async (long surecNo, SdVa01Service va01) =>
{
    await using var c = Db();
    var (talep, kalemler, onay) = await GetTalepTamAsync(c, surecNo);
    if (talep == null && kalemler.Count == 0) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var savedOv = ParseOverride((string?)onay?.va01_override);
    var va01Varsayilan = talep != null ? va01.HazirlaTalepPayload(talep, kalemler, savedOv) : null;
    var kontrol = SdRuleEngine.Degerlendir(talep, kalemler, (string?)onay?.onay_durumu);
    var aiGecmis = await c.QueryAsync(
        "SELECT id, analiz_turu, baslik, sonuc_metni, model_bilgisi, olusturuldu FROM sd.ai_analiz_log WHERE surec_no = @surecNo ORDER BY id DESC LIMIT 10",
        new { surecNo });
    var va01Gecmis = await c.QueryAsync(@"
        SELECT id, surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
               doldurulan::text AS doldurulan, uyarilar::text AS uyarilar,
               popuplar::text AS popuplar, sistem_mesajlari::text AS sistem_mesajlari,
               eksiklik_gunlugu::text AS eksiklik_gunlugu, python_hatasi,
               ai_duzeltme_yapildi, ai_model, betik_yedek_yolu, olusturuldu
        FROM sd.va01_calisma_log
        WHERE surec_no = @surecNo
        ORDER BY id DESC LIMIT 10",
        new { surecNo });

    return Results.Ok(new { talep, kalemler, kontrol, onay, va01Varsayilan, aiGecmis, va01Gecmis });
});

// ---- Onay / İstisna Kararı Kaydetme ----
api.MapPost("/talepler/{surecNo:long}/onayla", async (long surecNo, OnayIstekDto dto) =>
{
    await using var c = Db();
    var (talep, kalemler, _) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var onKontrol = SdRuleEngine.Degerlendir(talep, kalemler, null);
    if (dto.Onayla && onKontrol.KirmiziSayisi > 0)
        return Results.BadRequest(new { hata = $"Bu talepte {onKontrol.KirmiziSayisi} adet Kırmızı (engelleyici) kural ihlali var. Düzeltilmeden onaylanamaz." });

    var yeniDurum = dto.Onayla ? "Onaylandı" : "Bekliyor";
    var uyariKodlari = JsonSerializer.Serialize(onKontrol.Bulgular.Select(b => b.Kod).Distinct().ToList());

    await c.ExecuteAsync(@"
        INSERT INTO sd.talep_onay (surec_no, onay_durumu, onaylayan, istisna_notu, onaylanan_uyarilar, girilen_sd_no, guncellendi)
        VALUES (@surecNo, @durum, @onaylayan, @not, CAST(@uyarilar AS jsonb), @sdNo, NOW())
        ON CONFLICT (surec_no) DO UPDATE SET
            onay_durumu = EXCLUDED.onay_durumu,
            onaylayan = EXCLUDED.onaylayan,
            istisna_notu = EXCLUDED.istisna_notu,
            onaylanan_uyarilar = EXCLUDED.onaylanan_uyarilar,
            girilen_sd_no = COALESCE(NULLIF(EXCLUDED.girilen_sd_no, ''), sd.talep_onay.girilen_sd_no),
            guncellendi = NOW();",
        new
        {
            surecNo,
            durum = yeniDurum,
            onaylayan = string.IsNullOrWhiteSpace(dto.Onaylayan) ? "SD Giriş Sorumlusu" : dto.Onaylayan.Trim(),
            not = dto.IstisnaNotu?.Trim(),
            uyarilar = uyariKodlari,
            sdNo = dto.GirilenSdNo?.Trim()
        });

    var guncelKontrol = SdRuleEngine.Degerlendir(talep, kalemler, yeniDurum);
    return Results.Ok(new { mesaj = dto.Onayla ? "Talep SAP VA01 girişi için onaylandı." : "Onay geri alındı.", kontrol = guncelKontrol });
});

// ---- VA01 Başlık/Muhatap/Tarih Düzenlemelerini Kaydetme ----
api.MapPost("/talepler/{surecNo:long}/va01-kaydet", async (long surecNo, Va01OverrideDto ov) =>
{
    await using var c = Db();
    var ovJson = JsonSerializer.Serialize(ov);
    await c.ExecuteAsync(@"
        INSERT INTO sd.talep_onay (surec_no, onay_durumu, va01_override, guncellendi)
        VALUES (@surecNo, 'Bekliyor', CAST(@ov AS jsonb), NOW())
        ON CONFLICT (surec_no) DO UPDATE SET
            va01_override = CAST(@ov AS jsonb),
            guncellendi = NOW();", new { surecNo, ov = ovJson });
    return Results.Ok(new { mesaj = "VA01 alan bilgileri kaydedildi." });
});

// ---- SAP VA01 Aç & Doldur (KAYDETMEDEN KULLANICIYA BIRAKIR!) ----
api.MapPost("/talepler/{surecNo:long}/va01-ac", async (long surecNo, Va01AcIstek istek, SdVa01Service va01, CancellationToken ct) =>
{
    await using var c = Db();
    var (talep, kalemler, onay) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var kontrol = SdRuleEngine.Degerlendir(talep, kalemler, (string?)onay?.onay_durumu);
    if (!kontrol.Va01Acilabilir)
    {
        return Results.BadRequest(new
        {
            hata = kontrol.KirmiziSayisi > 0
                ? "Kırmızı engelleyici hatalar giderilmeden VA01 açılamaz."
                : "Sarı/Turuncu uyarılar mevcut. Lütfen önce uyarıları inceleyip 'Onayla' butonuna basın."
        });
    }

    istek.Override ??= ParseOverride((string?)onay?.va01_override);
    var ovJson = istek.Override != null ? JsonSerializer.Serialize(istek.Override) : null;

    var sonuc = await va01.AcVeDoldurAsync(talep, kalemler, istek, ct);
    if (sonuc.Ok)
    {
        await c.ExecuteAsync(@"
            INSERT INTO sd.talep_onay (surec_no, onay_durumu, va01_override, va01_acildi_mi, son_va01_tarihi, guncellendi)
            VALUES (@surecNo, 'VA01 Açıldı', CAST(@ov AS jsonb), TRUE, NOW(), NOW())
            ON CONFLICT (surec_no) DO UPDATE SET
                va01_override = COALESCE(CAST(@ov AS jsonb), sd.talep_onay.va01_override),
                va01_acildi_mi = TRUE,
                son_va01_tarihi = NOW(),
                guncellendi = NOW();", new { surecNo, ov = ovJson });
    }

    // Hata durumunda dahi popuplar, sistemMesajlari, eksiklikGunlugu ve denemeGecmisi telemetrisinin
    // arayüzde eksiksiz görüntülenebilmesi için tam sonuc nesnesini döndürürüz (UI sonuc.ok alanını kontrol eder).
    return Results.Ok(sonuc);
});

// ---- Süreç Bazlı VA01 Çalışma & Telemetri Logları ----
api.MapGet("/talepler/{surecNo:long}/va01-loglar", async (long surecNo) =>
{
    await using var c = Db();
    var rows = await c.QueryAsync(@"
        SELECT id, surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
               doldurulan::text AS doldurulan, uyarilar::text AS uyarilar,
               popuplar::text AS popuplar, sistem_mesajlari::text AS sistem_mesajlari,
               eksiklik_gunlugu::text AS eksiklik_gunlugu, ekran_snapshot::text AS ekran_snapshot,
               python_hatasi, ai_duzeltme_yapildi, ai_model, betik_yedek_yolu, olusturuldu
        FROM sd.va01_calisma_log
        WHERE surec_no = @surecNo
        ORDER BY id DESC LIMIT 15", new { surecNo });
    return Results.Ok(rows);
});

// ---- 2. LLM Suite Flow ile Manuel VA01 Betiği Onarımı (+ İsteğe Bağlı Tekrar Deneme) ----
api.MapPost("/talepler/{surecNo:long}/va01-ai-onar", async (long surecNo, Va01AiOnarIstekDto dto, SdVa01Service va01, CancellationToken ct) =>
{
    await using var c = Db();
    var (talep, kalemler, onay) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var savedOv = dto.Override ?? ParseOverride((string?)onay?.va01_override);
    var payload = new
    {
        talep = va01.HazirlaTalepPayload(talep, kalemler, savedOv),
        kalemler = va01.HazirlaKalemlerPayload(kalemler)
    };

    // En son çalışmaya ait hata/popup/eksiklik günlüğü kaydını yükle
    Va01AcSonuc? sonSonuc = null;
    var sonLog = await c.QueryFirstOrDefaultAsync(@"
        SELECT basarili, hata_kodu, mesaj, sap_durum_cubugu,
               doldurulan::text AS doldurulan, uyarilar::text AS uyarilar,
               popuplar::text AS popuplar, sistem_mesajlari::text AS sistem_mesajlari,
               eksiklik_gunlugu::text AS eksiklik_gunlugu, ekran_snapshot::text AS ekran_snapshot,
               python_hatasi
        FROM sd.va01_calisma_log
        WHERE surec_no = @surecNo
        ORDER BY id DESC LIMIT 1", new { surecNo });

    static JsonElement? ParseJsonEl(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return null;
        try { using var d = JsonDocument.Parse(raw); return d.RootElement.Clone(); } catch { return null; }
    }

    if (sonLog != null)
    {
        sonSonuc = new Va01AcSonuc
        {
            Ok = (bool)sonLog.basarili,
            HataKodu = (string?)sonLog.hata_kodu,
            Mesaj = (string?)sonLog.mesaj ?? "",
            SapDurumCubugu = (string?)sonLog.sap_durum_cubugu,
            Popuplar = ParseJsonEl((string?)sonLog.popuplar),
            SistemMesajlari = ParseJsonEl((string?)sonLog.sistem_mesajlari),
            EksiklikGunlugu = ParseJsonEl((string?)sonLog.eksiklik_gunlugu),
            EkranSnapshot = ParseJsonEl((string?)sonLog.ekran_snapshot),
            PythonHatasi = (string?)sonLog.python_hatasi
        };
    }

    var (ok, mesaj, model, yedekYolu) = await va01.AiIleBetikOnarAsync(surecNo, sonSonuc, payload, dto.EkTalimat, ct);
    if (!ok)
        return Results.BadRequest(new { hata = mesaj, model });

    Va01AcSonuc? tekrarSonucu = null;
    if (dto.TekrarDene)
    {
        var tekrarIstek = new Va01AcIstek
        {
            SapUser = dto.SapUser,
            SapPassword = dto.SapPassword,
            ReuseOpenSession = dto.ReuseOpenSession ?? true,
            CheckIncompletionLog = true,
            OtoAiDuzelt = false, // Az önce onardık, tek sefer dene
            Override = savedOv
        };
        tekrarSonucu = await va01.AcVeDoldurAsync(talep, kalemler, tekrarIstek, ct);
    }

    return Results.Ok(new
    {
        ok = true,
        mesaj,
        model,
        yedekYolu,
        betik = va01.AktifBetikBilgisi(),
        tekrarSonucu
    });
});

// ---- Uzak PC / VDI için Şifresiz İndirilebilir VA01 .vbs Scripti ----
api.MapGet("/talepler/{surecNo:long}/va01-script.vbs", async (long surecNo, SdVa01Service va01) =>
{
    await using var c = Db();
    var (talep, kalemler, onay) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var kontrol = SdRuleEngine.Degerlendir(talep, kalemler, (string?)onay?.onay_durumu);
    if (!kontrol.Va01Acilabilir)
        return Results.BadRequest(new { hata = "VA01 scripti indirmek için önce talebi onaylayın." });

    var savedOv = ParseOverride((string?)onay?.va01_override);
    var vbs = va01.VbsUret(talep, kalemler, savedOv);
    var bytes = Encoding.UTF8.GetPreamble().Concat(Encoding.UTF8.GetBytes(vbs)).ToArray();
    return Results.File(bytes, "text/vbscript", $"VA01_Taslak_{surecNo}.vbs");
});

// ---- AI 1: Akıllı SD Talep Denetçisi (Bağımsız veya Şartname Kural Setli) ----
api.MapPost("/talepler/{surecNo:long}/ai-denetim", async (long surecNo, HttpRequest req, SdAiService ai) =>
{
    await using var c = Db();
    var (talep, kalemler, onay) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    AiDenetimIstekDto? istek = null;
    try
    {
        if (req.ContentLength is > 0)
            istek = await JsonSerializer.DeserializeAsync<AiDenetimIstekDto>(req.Body, new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
    }
    catch { }

    bool kurallariDahilEt = istek?.KurallariDahilEt ?? false;
    string sys;
    string veriOzeti;
    var jsonOpt = new JsonSerializerOptions
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    if (!kurallariDahilEt)
    {
        sys = @"Sen deneyimli bir SAP SD (Satış ve Dağıtım), ERP veri kalitesi ve ticari sipariş analistisin.
Sana yalnızca veritabanındaki ham SD talep başlığı ve kalem verileri veriliyor; herhangi bir hazır iç kural listesi dayatılmamaktadır.
Kendi SAP SD, sözleşme, fiyatlandırma, teslimat ve lojistik bilginle verileri özgürce incele:
- Boş, eksik veya birbiriyle çelişen alanları,
- Tarih, miktar, birim fiyat, para birimi, muhatap ve kalem yapısındaki dikkat çekici noktaları,
- SAP VA01 girişi öncesinde tamamlanması veya teyit edilmesi faydalı olacak pratik önerileri paylaş.
Yanıtını Türkçe, okunması keyifli Markdown başlıkları (##), kalın vurgular (**), gerekirse özet tablolar ve anlamlı simge/emojilerle (✅, ⚠️, 🔴, 📌, 💡 vb.) zenginleştirerek yaz.";

        veriOzeti = JsonSerializer.Serialize(new
        {
            talep = talep.Where(kv => kv.Key != "ham_veri").ToDictionary(k => k.Key, v => v.Value),
            kalemler = kalemler.Select(k => k.Where(kv => kv.Key != "ham_veri").ToDictionary(x => x.Key, v => v.Value))
        }, jsonOpt);
    }
    else
    {
        var kontrol = SdRuleEngine.Degerlendir(talep, kalemler, (string?)onay?.onay_durumu);
        sys = @"Sen ASELSAN UGES TYM SAP SD (Satış ve Dağıtım) Kıdemli Uzman Denetçisisin.
Görevin, SAP VA01 ekranında SD siparişi açılmadan önce talep başlığını, kalem yapısını ve sistemin bulduğu kural uyarılarını UGES TYM SD Giriş Şartnamesi'ne göre analiz etmektir.
Özellikle şu noktalara dikkat et:
1) HIZMET / SOZLESME BEDELI gibi sanal kalemler ile fiziksel teslimat kalemlerinin ayrımı, alt kalem (Üst Kalem) bağlantılarının MRP/BOM patlamasına etkisi,
2) Kalem tipleri (Y210 bedelli, Y21F bedelsiz alt kalem, TAS/TAD vb.) ile birim fiyat ve garanti sürelerinin tutarlılığı,
3) Hazır Edim Tarihi ile Teslim Tarihi arasındaki kabul marjının makullüğü (ÜPM MIP onayı gereksinimi),
4) CRM Teklif No, Sözleşme İmza Tarihi, Muhataplar ve PYP öğelerinin tamlığı.
Yanıtını Türkçe, Markdown başlıkları (##), kalın vurgular (**), tablolar ve anlamlı simge/emojilerle (✅, ⚠️, 🔴, 📌, 💡) net şekilde yaz.";

        veriOzeti = JsonSerializer.Serialize(new
        {
            talep = talep.Where(kv => kv.Key != "ham_veri").ToDictionary(k => k.Key, v => v.Value),
            kalemler = kalemler.Select(k => k.Where(kv => kv.Key != "ham_veri").ToDictionary(x => x.Key, v => v.Value)),
            kuralMotoru = kontrol
        }, jsonOpt);
    }

    var ek = string.IsNullOrWhiteSpace(istek?.EkTalimat) ? "" : $"\n\nEk odak/talimat: {istek.EkTalimat}";
    var (yanit, model, hata) = await ai.TamamlaAsync(sys, $"Aşağıdaki SD talebini incele:{ek}\n{veriOzeti}");
    if (hata != null || string.IsNullOrWhiteSpace(yanit))
        return Results.BadRequest(new { hata = hata ?? "AI servisinden boş yanıt döndü." });

    var logBaslik = kurallariDahilEt ? "AI Denetimi (Şartname Kural Setli)" : "AI Yorumu (Bağımsız / Kuralsız)";
    await c.ExecuteAsync(
        "INSERT INTO sd.ai_analiz_log (surec_no, analiz_turu, baslik, sonuc_metni, model_bilgisi) VALUES (@surecNo, 'denetim', @baslik, @yanit, @model)",
        new { surecNo, baslik = logBaslik, yanit = yanit.Trim(), model });

    return Results.Ok(new { yanit = yanit.Trim(), model, baslik = logBaslik });
});

// ---- AI 2: Sözleşme / PO Metni ↔ SD Talep Çapraz Kıyaslama ----
api.MapPost("/talepler/{surecNo:long}/ai-sozlesme-kiyas", async (long surecNo, HttpRequest req, SdAiService ai) =>
{
    await using var c = Db();
    var (talep, kalemler, _) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    string sozlesmeMetni = "";
    string kaynakAd = "Yapıştırılan Sözleşme Metni";

    if (req.HasFormContentType)
    {
        var form = await req.ReadFormAsync();
        sozlesmeMetni = form["metin"].ToString();
        if (form.Files.Count > 0)
        {
            var f = form.Files[0];
            kaynakAd = f.FileName;
            using var ms = new MemoryStream();
            await f.CopyToAsync(ms);
            ms.Position = 0;
            sozlesmeMetni = SdAiService.BelgedenMetinCikar(ms, f.FileName);
        }
    }

    if (string.IsNullOrWhiteSpace(sozlesmeMetni))
        return Results.BadRequest(new { hata = "Kıyaslama için bir sözleşme (.docx / .txt) yükleyin veya sözleşme/PO metnini yapıştırın." });

    if (sozlesmeMetni.Length > 18000) sozlesmeMetni = sozlesmeMetni[..18000];

    var sys = @"Sen ASELSAN UGES TYM Sözleşme ve SAP SD Uyum Denetçisisin (Şartname Md. 5 ve Md. 6).
Sana verilen Sözleşme/PO metni ile SD Talep verilerini çapraz kontrol et:
- Sözleşme No / Adı,
- Orijinal Sözleşme Tutarı ve Para Birimi,
- Teslimat Kalemleri, Miktarlar ve Birim Fiyatlar,
- Sözleşme İmza / Teslimat Tarihleri,
- Garanti Süreleri ve Incoterms şartları.
Uyumlu olanları ✓, uyuşmayan veya eksik olanları ⚠ ile tablo/madde halinde açıkça raporla.";

    var talepJson = JsonSerializer.Serialize(new
    {
        talep = talep.Where(kv => kv.Key != "ham_veri").ToDictionary(k => k.Key, v => v.Value),
        kalemler = kalemler.Select(k => k.Where(kv => kv.Key != "ham_veri").ToDictionary(x => x.Key, v => v.Value))
    });

    var (yanit, model, hata) = await ai.TamamlaAsync(sys, $"[SD TALEP VERİSİ]\n{talepJson}\n\n[SÖZLEŞME / PO METNİ ({kaynakAd})]\n{sozlesmeMetni}");
    if (hata != null || string.IsNullOrWhiteSpace(yanit))
        return Results.BadRequest(new { hata = hata ?? "AI servisinden boş yanıt döndü." });

    await c.ExecuteAsync(
        "INSERT INTO sd.ai_analiz_log (surec_no, analiz_turu, baslik, sonuc_metni, model_bilgisi) VALUES (@surecNo, 'sozlesme_kiyas', @baslik, @yanit, @model)",
        new { surecNo, baslik = $"Sözleşme Kıyaslama ({kaynakAd})", yanit = yanit.Trim(), model });

    return Results.Ok(new { yanit = yanit.Trim(), model });
}).DisableAntiforgery();

// ---- AI 3: İlgili Birime (Talep Eden / ÜPM MIP / PKD) Mail Taslağı Üretme ----
api.MapPost("/talepler/{surecNo:long}/ai-mail-taslak", async (long surecNo, MailTaslakIstekDto dto, SdAiService ai) =>
{
    await using var c = Db();
    var (talep, kalemler, _) = await GetTalepTamAsync(c, surecNo);
    if (talep == null) return Results.NotFound(new { hata = "Talep bulunamadı." });

    var kontrol = SdRuleEngine.Degerlendir(talep, kalemler, null);
    var hedefAciklama = (dto.Hedef ?? "talep_eden").ToLowerInvariant() switch
    {
        "mip" => "ÜPM MIP Sorumlusuna: Şartname Md. 9 kapsamında kalemlerin Malzeme Hazır Edim Tarihlerinin üretim planlaması açısından uygunluk onayı talebi.",
        "pkd" => "TYM PKD Sorumlusuna: Şartname Md. 5, 7 ve 8 kapsamında sözleşme-form uyumu, stok numarası / BOM yapısı ve hizmet-malzeme ayrımı teyidi.",
        "gssym" => "Gelir ve Satış Sözleşmeleri Yönetimi Müdürlüğüne: Şartname Md. 4 kapsamında geçmiş yıla ait sözleşme imza tarihi / eksik müşteri kodu onayı.",
        _ => "Talebi açan personele: Tespit edilen eksik ve uyarıların düzeltilmesi / teyit edilmesi talebi."
    };

    var sys = @"Sen ASELSAN UGES TYM SD Giriş Sorumlusu adına kurumsal, net ve kibar e-posta taslağı hazırlayan bir asistansın.
İlk satırda 'Konu: ...' yaz, ardından doğrudan kopyalanıp Outlook'a yapıştırılabilecek kurumsal e-posta metnini oluştur.";

    var veri = JsonSerializer.Serialize(new
    {
        hedef = hedefAciklama,
        ekNot = dto.EkNot,
        surecNo,
        belgeNo = talep.TryGetValue("belge_no", out var bn) ? bn : null,
        talepEden = talep.TryGetValue("talep_eden_ad_soyad", out var te) ? te : null,
        kalemler = kalemler.Select(k => new
        {
            kalemNo = k["kalem_no"],
            malzemeNo = k["malzeme_no"],
            miktar = k["miktar"],
            hazirEdim = k["hazir_edim_tarihi"],
            teslim = k["teslim_tarihi"],
            pyp = k["pyp_ogesi"]
        }),
        uyarilarVeHatalar = kontrol.Bulgular
    });

    var (yanit, model, hata) = await ai.TamamlaAsync(sys, veri);
    if (hata != null || string.IsNullOrWhiteSpace(yanit))
        return Results.BadRequest(new { hata = hata ?? "AI servisinden boş yanıt döndü." });

    await c.ExecuteAsync(
        "INSERT INTO sd.ai_analiz_log (surec_no, analiz_turu, baslik, sonuc_metni, model_bilgisi) VALUES (@surecNo, 'mail_taslak', @baslik, @yanit, @model)",
        new { surecNo, baslik = $"Mail Taslağı ({dto.Hedef ?? "talep_eden"})", yanit = yanit.Trim(), model });

    return Results.Ok(new { yanit = yanit.Trim(), model });
});

app.MapFallbackToFile("index.html");

var anaYerelIp = SdMcpServer.YerelIpAdresleri().FirstOrDefault() ?? "localhost";
app.Logger.LogInformation("[SD] UGES SD Kontrol Standalone Uygulaması: http://localhost:{Port} (Swagger: /swagger) — DB: {Host}/{Db} (şema: {Schema})",
    envCfg.BackendPort, envCfg.DbHost, envCfg.DbName, envCfg.DbSchema);
app.Logger.LogInformation("[MCP-1] LLM Suite SD Analiz MCP Sunucusu: http://{Ip}:{Port}/sse (SSE) ve /mcp (Streamable HTTP){Auth}",
    anaYerelIp, envCfg.McpPort,
    string.IsNullOrWhiteSpace(envCfg.McpApiKey) ? "" : " — x-api-key gerekli");
app.Logger.LogInformation("[MCP-2] VA01 Eksiklik Günlüğü & Kod Düzeltme MCP Sunucusu (+1 Port): http://{Ip}:{Port}/sse (SSE) ve /mcp (Streamable HTTP)",
    anaYerelIp, envCfg.Va01McpPort);
app.Run();

public record OnayIstekDto(bool Onayla, string? Onaylayan, string? IstisnaNotu, string? GirilenSdNo);
public record MailTaslakIstekDto(string? Hedef, string? EkNot);
public record LlmSuiteAyarDto(
    string? BaseUrl,
    string? FlowId,
    string? ApiKey,
    int? TimeoutSec,
    string? ChatInputId,
    bool? SslDogrula,
    string? Va01FlowBaseUrl = null,
    string? Va01FlowId = null,
    string? Va01FlowApiKey = null,
    int? Va01FlowTimeoutSec = null,
    string? Va01FlowChatInputId = null,
    bool? Va01OtoDuzeltAktif = null,
    int? Va01OtoDuzeltMaxDeneme = null,
    int? McpPort = null,
    int? Va01McpPort = null,
    string? AiApiUrl = null,
    string? AiApiKey = null,
    string? AiModel = null,
    string? McpPublicUrl = null,
    string? Va01McpPublicUrl = null);
public record LlmSuiteAnalizDto(string? EkTalimat, bool VeriyiEkle, string? OzelPrompt, bool KurallariDahilEt = false);
public record AiDenetimIstekDto(bool KurallariDahilEt = false, string? EkTalimat = null);
public record McpAracDeneDto(string Name, string? ArgumentsJson);
public record Va01AiOnarIstekDto(
    string? EkTalimat = null,
    bool TekrarDene = false,
    string? SapUser = null,
    string? SapPassword = null,
    bool? ReuseOpenSession = true,
    Va01OverrideDto? Override = null);
