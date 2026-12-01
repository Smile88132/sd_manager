using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Channels;
using Dapper;
using Npgsql;

namespace SdKontrol.API.Services;

/// <summary>
/// UGES SD Kontrol — 2. Bağımsız MCP Sunucusu (VA01 Otomasyon, Eksiklik Günlüğü & Betik Düzeltme MCP).
/// İlk MCP sunucusunun portuna +1 eklenerek çalışır (örn: MCP_PORT=5001 ise 5002, 5101 ise 5102).
/// ASELSAN LLM Suite içindeki 2. Kod Düzeltme (Coding Assistant) akışına:
///   • Aktif Python VA01 betiğini (va01_fill.py),
///   • Son VA01 çalışmasındaki tüm SAP popuplarını, sbar sistem mesajlarını, Eksiklik Günlüğü (=AUFB) kayıtlarını ve ekran kontrol ağacını,
///   • İlgili SD talebinin tam payload + ham veritabanı alanlarını,
///   • KKP CANLI SAP GUI VA01 teknik alan sözlüğünü ve KESİN KAYIT YASAĞI kurallarını sunar.
/// </summary>
public sealed class SdVa01McpServer
{
    private static readonly string[] DesteklenenSurumler = { "2025-06-18", "2025-03-26", "2024-11-05" };
    private static readonly JsonSerializerOptions JsonOpt = new() { WriteIndented = false };
    private static readonly JsonSerializerOptions PrettyJson = new()
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    private readonly EnvConfig _env;
    private readonly SdVa01Service _va01;
    private readonly SdMcpServer _sdMcp;
    private readonly ILogger<SdVa01McpServer> _logger;
    private readonly ConcurrentDictionary<string, Channel<string>> _sseSessions = new();

    public SdVa01McpServer(
        EnvConfig env,
        SdVa01Service va01,
        SdMcpServer sdMcp,
        ILogger<SdVa01McpServer> logger)
    {
        _env = env;
        _va01 = va01;
        _sdMcp = sdMcp;
        _logger = logger;
    }

    public object BaglantiBilgisi()
    {
        var port = _env.Va01McpPort;
        var host = Dns.GetHostName();
        var ipler = SdMcpServer.YerelIpAdresleri();
        var anaAdres = !string.IsNullOrWhiteSpace(_env.Va01McpPublicUrl)
            ? _env.Va01McpPublicUrl.TrimEnd('/')
            : $"http://{(ipler.FirstOrDefault() ?? host)}:{port}";
        return new
        {
            port,
            bazMcpPort = _env.McpPort,
            bilgisayarAdi = host,
            ipAdresleri = ipler,
            sseUrl = $"{anaAdres}/sse",
            streamableUrl = $"{anaAdres}/mcp",
            alternatifUrller = ipler.Select(ip => $"http://{ip}:{port}/sse").Append($"http://{host}:{port}/sse").Distinct().ToList(),
            apiKeyGerekli = !string.IsNullOrWhiteSpace(_env.McpApiKey),
            araclar = AracTanimlari().Select(t => t!["name"]!.GetValue<string>()).ToList(),
            langflowJson = JsonSerializer.Serialize(new
            {
                mcpServers = new Dictionary<string, object>
                {
                    ["uges_va01_fixer_mcp"] = string.IsNullOrWhiteSpace(_env.McpApiKey)
                        ? new { url = $"{anaAdres}/sse" }
                        : new { url = $"{anaAdres}/sse", headers = new Dictionary<string, string> { ["x-api-key"] = _env.McpApiKey } }
                }
            }, new JsonSerializerOptions { WriteIndented = true })
        };
    }

    public async Task DispatchAsync(HttpContext ctx)
    {
        var path = (ctx.Request.Path.Value ?? "/").TrimEnd('/').ToLowerInvariant();
        var method = ctx.Request.Method.ToUpperInvariant();

        ctx.Response.Headers["Access-Control-Allow-Origin"] = "*";
        ctx.Response.Headers["Access-Control-Allow-Headers"] = "*";
        ctx.Response.Headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS";
        ctx.Response.Headers["Access-Control-Expose-Headers"] = "Mcp-Session-Id";
        if (method == "OPTIONS") { ctx.Response.StatusCode = 204; return; }

        if (path is "" or "/health")
        {
            if (method == "POST")
            {
                if (!YetkiliMi(ctx)) { ctx.Response.StatusCode = 401; return; }
                await StreamableHttpPostAsync(ctx);
                return;
            }
            if (method == "GET" && ctx.Request.Headers.Accept.ToString().Contains("text/event-stream", StringComparison.OrdinalIgnoreCase))
            {
                if (!YetkiliMi(ctx)) { ctx.Response.StatusCode = 401; return; }
                await SseBaglantiAsync(ctx);
                return;
            }

            await ctx.Response.WriteAsJsonAsync(new
            {
                durum = "OK",
                sunucu = "UGES VA01 Eksiklik Günlüğü & Kod Düzeltme MCP Sunucusu (+1 Port)",
                baglanti = BaglantiBilgisi()
            });
            return;
        }

        if (!YetkiliMi(ctx))
        {
            ctx.Response.StatusCode = 401;
            await ctx.Response.WriteAsJsonAsync(new { hata = "MCP API anahtarı geçersiz (x-api-key veya Authorization: Bearer)." });
            return;
        }

        switch (path)
        {
            case "/mcp" when method == "POST":
                await StreamableHttpPostAsync(ctx);
                return;
            case "/mcp" when method == "GET":
                ctx.Response.StatusCode = 405;
                ctx.Response.Headers["Allow"] = "POST, DELETE";
                return;
            case "/mcp" when method == "DELETE":
                ctx.Response.StatusCode = 200;
                return;
            case "/sse" when method == "GET":
                await SseBaglantiAsync(ctx);
                return;
            case "/messages" when method == "POST":
                await SseMesajAsync(ctx);
                return;
            default:
                ctx.Response.StatusCode = 404;
                await ctx.Response.WriteAsJsonAsync(new { hata = $"VA01 MCP uç noktası bulunamadı: {method} {path}. Kullanın: POST /mcp veya GET /sse" });
                return;
        }
    }

    private bool YetkiliMi(HttpContext ctx)
    {
        var key = _env.McpApiKey;
        if (string.IsNullOrWhiteSpace(key)) return true;
        var h = ctx.Request.Headers;
        if (h.TryGetValue("x-api-key", out var k1) && k1.ToString() == key) return true;
        if (h.TryGetValue("Authorization", out var auth) && auth.ToString().Trim() == $"Bearer {key}") return true;
        if (ctx.Request.Query.TryGetValue("api_key", out var q) && q.ToString() == key) return true;
        return false;
    }

    private async Task StreamableHttpPostAsync(HttpContext ctx)
    {
        JsonNode? body;
        try
        {
            body = await JsonNode.ParseAsync(ctx.Request.Body, cancellationToken: ctx.RequestAborted);
        }
        catch (Exception ex)
        {
            ctx.Response.StatusCode = 400;
            await ctx.Response.WriteAsJsonAsync(Hata(null, -32700, $"JSON ayrıştırma hatası: {ex.Message}"));
            return;
        }

        var yanitlar = new JsonArray();
        var initializeVar = false;
        IEnumerable<JsonNode?> mesajlar = body is JsonArray arr ? arr : new[] { body };
        foreach (var m in mesajlar)
        {
            if (m is not JsonObject mo) continue;
            if (mo["method"]?.GetValue<string>() == "initialize") initializeVar = true;
            var y = await IsleAsync(mo, ctx.RequestAborted);
            if (y != null) yanitlar.Add(y);
        }

        if (initializeVar)
            ctx.Response.Headers["Mcp-Session-Id"] = Guid.NewGuid().ToString("N");

        if (yanitlar.Count == 0)
        {
            ctx.Response.StatusCode = 202;
            return;
        }

        ctx.Response.ContentType = "application/json; charset=utf-8";
        var cikti = body is JsonArray ? yanitlar.ToJsonString(JsonOpt) : yanitlar[0]!.ToJsonString(JsonOpt);
        await ctx.Response.WriteAsync(cikti, Encoding.UTF8);
    }

    private async Task SseBaglantiAsync(HttpContext ctx)
    {
        var sessionId = Guid.NewGuid().ToString("N");
        var ch = Channel.CreateUnbounded<string>();
        _sseSessions[sessionId] = ch;

        ctx.Response.Headers["Content-Type"] = "text/event-stream";
        ctx.Response.Headers["Cache-Control"] = "no-cache, no-transform";
        ctx.Response.Headers["Connection"] = "keep-alive";
        ctx.Response.Headers["X-Accel-Buffering"] = "no";

        var ct = ctx.RequestAborted;
        _logger.LogInformation("[VA01-MCP] SSE bağlantısı açıldı: {Session} ({Ip})", sessionId, ctx.Connection.RemoteIpAddress);
        try
        {
            await ctx.Response.WriteAsync($"event: endpoint\ndata: /messages?session_id={sessionId}\n\n", ct);
            await ctx.Response.Body.FlushAsync(ct);

            while (!ct.IsCancellationRequested)
            {
                using var bekle = CancellationTokenSource.CreateLinkedTokenSource(ct);
                bekle.CancelAfter(TimeSpan.FromSeconds(15));
                try
                {
                    if (await ch.Reader.WaitToReadAsync(bekle.Token))
                    {
                        while (ch.Reader.TryRead(out var msg))
                            await ctx.Response.WriteAsync($"event: message\ndata: {msg}\n\n", ct);
                        await ctx.Response.Body.FlushAsync(ct);
                    }
                }
                catch (OperationCanceledException) when (!ct.IsCancellationRequested)
                {
                    await ctx.Response.WriteAsync(": ping\n\n", ct);
                    await ctx.Response.Body.FlushAsync(ct);
                }
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { _logger.LogDebug(ex, "[VA01-MCP] SSE akışı kapandı"); }
        finally
        {
            _sseSessions.TryRemove(sessionId, out _);
            _logger.LogInformation("[VA01-MCP] SSE bağlantısı kapandı: {Session}", sessionId);
        }
    }

    private async Task SseMesajAsync(HttpContext ctx)
    {
        var sid = ctx.Request.Query["session_id"].ToString();
        if (string.IsNullOrEmpty(sid)) sid = ctx.Request.Query["sessionId"].ToString();
        if (!_sseSessions.TryGetValue(sid, out var ch))
        {
            ctx.Response.StatusCode = 404;
            await ctx.Response.WriteAsync("SSE oturumu bulunamadı (session_id).");
            return;
        }

        JsonNode? body;
        try { body = await JsonNode.ParseAsync(ctx.Request.Body, cancellationToken: ctx.RequestAborted); }
        catch (Exception ex)
        {
            ctx.Response.StatusCode = 400;
            await ctx.Response.WriteAsync($"JSON ayrıştırma hatası: {ex.Message}");
            return;
        }

        ctx.Response.StatusCode = 202;
        await ctx.Response.WriteAsync("Accepted");

        IEnumerable<JsonNode?> mesajlar = body is JsonArray arr ? arr : new[] { body };
        foreach (var m in mesajlar)
        {
            if (m is not JsonObject mo) continue;
            var y = await IsleAsync(mo, CancellationToken.None);
            if (y != null) await ch.Writer.WriteAsync(y.ToJsonString(JsonOpt));
        }
    }

    public async Task<JsonObject?> IsleAsync(JsonObject msg, CancellationToken ct)
    {
        var id = msg["id"]?.DeepClone();
        var method = msg["method"]?.GetValue<string>() ?? "";
        var prms = msg["params"] as JsonObject;

        if (id == null) return null;

        try
        {
            switch (method)
            {
                case "initialize":
                {
                    var istenen = prms?["protocolVersion"]?.GetValue<string>() ?? DesteklenenSurumler[0];
                    var surum = DesteklenenSurumler.Contains(istenen) ? istenen : DesteklenenSurumler[0];
                    return Sonuc(id, new JsonObject
                    {
                        ["protocolVersion"] = surum,
                        ["capabilities"] = new JsonObject { ["tools"] = new JsonObject { ["listChanged"] = false } },
                        ["serverInfo"] = new JsonObject
                        {
                            ["name"] = "uges-va01-fixer-mcp",
                            ["title"] = "UGES SAP VA01 Eksiklik Günlüğü & Betik Düzeltme MCP",
                            ["version"] = "1.0.0"
                        },
                        ["instructions"] =
                            "SAP GUI VA01 (win32com) otomasyon betiğini (va01_fill.py) onarmak ve SAP Eksiklik Günlüğü (=AUFB), popup pencereleri ve sbar sistem mesajlarını gidermek için kullanılır. " +
                            "Önce 'va01_aktif_betik_getir' ve 'va01_son_calisma_logu' araçlarını çağır; gerekirse 'va01_talep_payload_getir' ve 'va01_sap_alan_sozlugu' ile alanları incele. " +
                            "KESİN KURAL: Siparişi kaydetmek (Ctrl+S / sendVKey(11) / btn[11] / =SICH / =SAVE / /S) HİÇBİR KOŞULDA YASAKTIR! Çıktı olarak yalnızca tam güncellenmiş Python betiğini üret."
                    });
                }
                case "ping":
                    return Sonuc(id, new JsonObject());
                case "tools/list":
                    return Sonuc(id, new JsonObject { ["tools"] = AracTanimlari() });
                case "tools/call":
                {
                    var ad = prms?["name"]?.GetValue<string>() ?? "";
                    var args = prms?["arguments"] as JsonObject ?? new JsonObject();
                    _logger.LogInformation("[VA01-MCP] Araç çağrısı: {Arac} {Args}", ad, args.ToJsonString());

                    // Eğer akış 1. MCP sunucusundaki sd_* araçlarını da çağırdıysa sorunsuz yönlendir
                    if (ad.StartsWith("sd_", StringComparison.OrdinalIgnoreCase))
                        return await _sdMcp.IsleAsync(msg, ct);

                    try
                    {
                        var metin = await AracCalistirAsync(ad, args, ct);
                        return Sonuc(id, new JsonObject
                        {
                            ["content"] = new JsonArray { new JsonObject { ["type"] = "text", ["text"] = metin } },
                            ["isError"] = false
                        });
                    }
                    catch (Exception ex)
                    {
                        _logger.LogWarning(ex, "[VA01-MCP] Araç hatası: {Arac}", ad);
                        return Sonuc(id, new JsonObject
                        {
                            ["content"] = new JsonArray { new JsonObject { ["type"] = "text", ["text"] = $"HATA ({ad}): {ex.Message}" } },
                            ["isError"] = true
                        });
                    }
                }
                case "resources/list":
                    return Sonuc(id, new JsonObject { ["resources"] = new JsonArray() });
                case "prompts/list":
                    return Sonuc(id, new JsonObject { ["prompts"] = new JsonArray() });
                default:
                    return Hata(id, -32601, $"Desteklenmeyen MCP metodu: {method}");
            }
        }
        catch (Exception ex)
        {
            return Hata(id, -32603, ex.Message);
        }
    }

    private static JsonObject Sonuc(JsonNode? id, JsonNode result) =>
        new() { ["jsonrpc"] = "2.0", ["id"] = id, ["result"] = result };

    private static JsonObject Hata(JsonNode? id, int code, string message) =>
        new() { ["jsonrpc"] = "2.0", ["id"] = id, ["error"] = new JsonObject { ["code"] = code, ["message"] = message } };

    private static JsonArray AracTanimlari()
    {
        static JsonObject Sema(JsonObject props, params string[] required)
        {
            var o = new JsonObject { ["type"] = "object", ["properties"] = props };
            if (required.Length > 0) o["required"] = new JsonArray(required.Select(r => (JsonNode)JsonValue.Create(r)!).ToArray());
            return o;
        }
        static JsonObject P(string type, string desc) => new() { ["type"] = type, ["description"] = desc };

        return new JsonArray
        {
            new JsonObject
            {
                ["name"] = "va01_aktif_betik_getir",
                ["description"] = "Şu anda çalışan va01_fill.py SAP GUI otomasyon Python betiğinin tam kaynak kodunu, giriş/çıkış sözleşmesini ve güvenlik kurallarını döner.",
                ["inputSchema"] = Sema(new JsonObject())
            },
            new JsonObject
            {
                ["name"] = "va01_son_calisma_logu",
                ["description"] = "SAP VA01 çalıştırmasından dönen son telemetri kaydını (tüm wnd[1]/wnd[2] popupları, sbar sistem mesajları, SAP Eksiklik Günlüğü [=AUFB] maddeleri, ekran kontrol ID snapshot'ı ve Python hatası) döner.",
                ["inputSchema"] = Sema(new JsonObject
                {
                    ["surec_no"] = P("integer", "Opsiyonel SD süreç numarası. Boş bırakılırsa en son VA01 çalışmasını getirir.")
                })
            },
            new JsonObject
            {
                ["name"] = "va01_talep_payload_getir",
                ["description"] = "Belirtilen SD süreç numarası için va01_fill.py'ye stdin üzerinden gönderilen tam JSON payload'ı ve veritabanındaki tüm ham kolonları (ham_veri) döner.",
                ["inputSchema"] = Sema(new JsonObject
                {
                    ["surec_no"] = P("integer", "SD süreç numarası (örn: 20609365)")
                }, "surec_no")
            },
            new JsonObject
            {
                ["name"] = "va01_sap_alan_sozlugu",
                ["description"] = "KKP CANLI SAP GUI VA01 ekran ID'leri, Eksiklik Günlüğü (=AUFB / Verileri tamamla F2) akışı, sekme kodları ve KESİN KAYIT YASAĞI (No-Save) kurallarını döner.",
                ["inputSchema"] = Sema(new JsonObject())
            },
            new JsonObject
            {
                ["name"] = "va01_deneme_gecmisi",
                ["description"] = "Son VA01 çalıştırma ve AI betik onarma denemelerinin özet listesini döner.",
                ["inputSchema"] = Sema(new JsonObject
                {
                    ["surec_no"] = P("integer", "Opsiyonel SD süreç numarası filtresi"),
                    ["limit"] = P("integer", "En fazla kayıt sayısı (varsayılan 15)")
                })
            },
            new JsonObject
            {
                ["name"] = "sd_talep_dataframe",
                ["description"] = "Tek bir SD sürecinin başlık alanlarını ve tüm kalemlerini DataFrame olarak döner.",
                ["inputSchema"] = Sema(new JsonObject
                {
                    ["surec_no"] = P("integer", "SD süreç numarası"),
                    ["format"] = P("string", "markdown | json | csv"),
                    ["kurallari_dahil_et"] = P("boolean", "Varsayılan false")
                }, "surec_no")
            }
        };
    }

    private async Task<string> AracCalistirAsync(string ad, JsonObject a, CancellationToken ct)
    {
        return ad switch
        {
            "va01_aktif_betik_getir" => await AktifBetikGetirAsync(ct),
            "va01_son_calisma_logu" => await SonCalismaLoguAsync(Long(a, "surec_no")),
            "va01_talep_payload_getir" => await TalepPayloadGetirAsync(Long(a, "surec_no") ?? 0),
            "va01_sap_alan_sozlugu" => SapAlanSozluguMetni(),
            "va01_deneme_gecmisi" => await DenemeGecmisiAsync(Long(a, "surec_no"), Int(a, "limit") ?? 15),
            _ => throw new InvalidOperationException($"Bilinmeyen VA01 MCP aracı: {ad}")
        };
    }

    private async Task<string> AktifBetikGetirAsync(CancellationToken ct)
    {
        var scriptPath = _va01.ResolveScriptPath();
        if (!File.Exists(scriptPath))
            return $"HATA: va01_fill.py bulunamadı ({scriptPath}).";

        var code = await File.ReadAllTextAsync(scriptPath, Encoding.UTF8, ct);
        var lineCount = code.Split('\n').Length;
        return $"# Aktif VA01 Betiği (`va01_fill.py` — {lineCount} satır)\n" +
               "## ZORUNLU SÖZLEŞME VE GÜVENLİK KURALLARI\n" +
               "1. Betik `sys.stdin` üzerinden UTF-8 JSON okur ve bitişte `print(\"RESULT_JSON:\" + json.dumps(res, ensure_ascii=False), flush=True)` basar.\n" +
               "2. **HİÇBİR KOŞULDA KAYDETME (SAVE) YAPILAMAZ!** `sendVKey(11)`, `btn[11]`, `=SICH`, `=SAVE`, `/S`, `menu[0]/menu[5]` kullanımı kesinlikle yasaktır ve güvenlik duvarı tarafından reddedilir!\n" +
               "3. Tüm popup pencereleri (`popuplar`), sistem mesajları (`sistemMesajlari`), SAP Eksiklik Günlüğü (`eksiklikGunlugu`) ve ekran kontrol özeti (`ekranSnapshot`) `RESULT_JSON` içinde döndürülmelidir.\n\n" +
               "```python\n" + code + "\n```";
    }

    private async Task<string> SonCalismaLoguAsync(long? surecNo)
    {
        await using var c = new NpgsqlConnection(_env.ConnectionString);
        var sql = surecNo is > 0
            ? @"SELECT id, surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
                       doldurulan::text AS doldurulan, uyarilar::text AS uyarilar,
                       popuplar::text AS popuplar, sistem_mesajlari::text AS sistem_mesajlari,
                       eksiklik_gunlugu::text AS eksiklik_gunlugu, ekran_snapshot::text AS ekran_snapshot,
                       python_hatasi, ai_duzeltme_yapildi, ai_model, olusturuldu
                FROM sd.va01_calisma_log
                WHERE surec_no = @surecNo
                ORDER BY id DESC LIMIT 1"
            : @"SELECT id, surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
                       doldurulan::text AS doldurulan, uyarilar::text AS uyarilar,
                       popuplar::text AS popuplar, sistem_mesajlari::text AS sistem_mesajlari,
                       eksiklik_gunlugu::text AS eksiklik_gunlugu, ekran_snapshot::text AS ekran_snapshot,
                       python_hatasi, ai_duzeltme_yapildi, ai_model, olusturuldu
                FROM sd.va01_calisma_log
                ORDER BY id DESC LIMIT 1";

        var row = await c.QueryFirstOrDefaultAsync(sql, new { surecNo });
        if (row == null)
            return surecNo is > 0
                ? $"Süreç {surecNo} için henüz VA01 çalışma kaydı bulunmuyor."
                : "Henüz hiçbir VA01 çalışma kaydı bulunmuyor.";

        return JsonSerializer.Serialize((IDictionary<string, object?>)row, PrettyJson);
    }

    private async Task<string> TalepPayloadGetirAsync(long surecNo)
    {
        if (surecNo <= 0) return "Geçerli bir surec_no girilmelidir.";
        await using var c = new NpgsqlConnection(_env.ConnectionString);
        var tRow = await c.QueryFirstOrDefaultAsync("SELECT *, ham_veri::text AS ham_veri FROM sd.talep WHERE surec_no = @surecNo", new { surecNo });
        var kRows = (await c.QueryAsync("SELECT *, ham_veri::text AS ham_veri FROM sd.talep_kalem WHERE surec_no = @surecNo ORDER BY kalem_no, id", new { surecNo }))
            .Select(r => (IDictionary<string, object?>)r).ToList();
        var oRow = await c.QueryFirstOrDefaultAsync("SELECT va01_override::text AS va01_override FROM sd.talep_onay WHERE surec_no = @surecNo", new { surecNo });

        if (tRow == null && kRows.Count == 0)
            return $"Süreç {surecNo} veritabanında bulunamadı.";

        var tDict = tRow != null ? (IDictionary<string, object?>)tRow : new Dictionary<string, object?>();
        Va01OverrideDto? ov = null;
        if (oRow?.va01_override is string ovJson && !string.IsNullOrWhiteSpace(ovJson))
        {
            try { ov = JsonSerializer.Deserialize<Va01OverrideDto>(ovJson, new JsonSerializerOptions { PropertyNameCaseInsensitive = true }); } catch { }
        }

        var obj = new
        {
            surec_no = surecNo,
            va01_talep_payload = _va01.HazirlaTalepPayload(tDict, kRows, ov),
            va01_kalemler_payload = _va01.HazirlaKalemlerPayload(kRows),
            veritabani_talep_satiri = tDict
        };
        return JsonSerializer.Serialize(obj, PrettyJson);
    }

    private async Task<string> DenemeGecmisiAsync(long? surecNo, int limit)
    {
        limit = Math.Clamp(limit, 1, 50);
        await using var c = new NpgsqlConnection(_env.ConnectionString);
        var rows = await c.QueryAsync(@"
            SELECT id, surec_no, deneme_no, basarili, hata_kodu, mesaj, sap_durum_cubugu,
                   ai_duzeltme_yapildi, ai_model, olusturuldu
            FROM sd.va01_calisma_log
            WHERE (@surecNo IS NULL OR surec_no = @surecNo)
            ORDER BY id DESC
            LIMIT @limit", new { surecNo, limit });
        return JsonSerializer.Serialize(rows, PrettyJson);
    }

    public static string SapAlanSozluguMetni() => @"# KKP CANLI SAP GUI VA01 Teknik Alan & Eksiklik Günlüğü Sözlüğü

## 1. KESİN GÜVENLİK VE ÖNCELİK KURALLARI
- **KAYIT YASAĞI**: Siparişi kaydetmek HİÇBİR KOŞULDA YASAKTIR! `sendVKey(11)` (Ctrl+S), `wnd[0]/tbar[0]/btn[11]`, `okcd = '/S'` / `'=SICH'` / `'=SAVE'` / `'=BUCH'`, `mbar/menu[0]/menu[5]` ASLA KULLANILAMAZ!
- **8 BAŞLIK EKSİĞİ DOLMADAN KALEM GİRME**: `Müşteri` (Son Kullanıcı Müşt.), `Aselsan sözleşme no`, `S.Ö. CRM Belge No`, `Fatura tipi`, `Orjinal sözleşme tutarı`, `Sözleşme başlangıcı`, `Sözleşme bitiş trh.` ve `Szl.imza tarihi` alanları Eksiklik Günlüğünde tamamen dolmadan KESİNLİKLE kalem verileri girilmez!
- **F4 MÜŞTERİ ARAMA (4. SATIR 'AD')**: F4 `Müşteriler (genel)` penceresinde 1. satırda (`[0,24]`) değil, 4. satırdaki `Ad` kutusunda (`txtG_SELFLD_TAB-LOW[3,24]`) arama yapılır!
- **KULLANILABİLİRLİK KONTROLÜ (ATP / `SAPLATPC` -> DEĞİŞTİR + F6)**: Kalem girişinde açılan `SAPLATPC` Kullanılabilirlik Kontrolü ekranında kontrolü boşverip doğrudan **Değiştir + F6 (`Shift+F6` = `sendVKey(18)` / `wnd[0]/tbar[1]/btn[18]` = 'Kontrol etmeden devam et')** ile geçilir!
- Betik tüm alanları doldurup eksiklik günlüğünü kontrol ettikten sonra VA01 Genel Bakış (`SAPMV45A`) ekranını açık bırakarak `RESULT_JSON:` dönmelidir.

## 2. Başlangıç Ekranı (`/nVA01` — SAPMV45A 0101)
- Sipariş Türü: `wnd[0]/usr/ctxtVBAK-AUART` (örn: ZSTD, Y210, ZEXP)
- Satış Organizasyonu: `wnd[0]/usr/ctxtVBAK-VKORG` (örn: 9990)
- Dağıtım Kanalı: `wnd[0]/usr/ctxtVBAK-VTWEG` (örn: 10, 30)
- Bölüm: `wnd[0]/usr/ctxtVBAK-SPART` (örn: 10, 00)
- Satış Bürosu / Grubu: `wnd[0]/usr/ctxtVBAK-VKBUR`, `wnd[0]/usr/ctxtVBAK-VKGRP`

## 3. Genel Bakış & Başlık Alanları (SAPMV45A 4001)
- Sipariş Veren: `wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUAGV-KUNNR`
- Malı Teslim Alan: `wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/subPART-SUB:SAPMV45A:4701/ctxtKUWEV-KUNNR`
- SAS Numarası: `wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/txtVBKD-BSTKD`
- SAS Tarihi: `wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBKD-BSTDK`
- Belge Para Birimi: `wnd[0]/usr/subSUBSCREEN_HEADER:SAPMV45A:4021/ctxtVBAK-WAERK`
- İstenen Teslim Tarihi: `.../ssubHEADER_FRAME:SAPMV45A:4440/ctxtRV45A-KETDAT`
- Ödeme Koşulu: `.../ssubHEADER_FRAME:SAPMV45A:4440/ctxtVBKD-ZTERM`
- Incoterms 1 & 2: `.../ctxtVBKD-INCO1`, `.../txtVBKD-INCO2` (veya `txtVBKD-INCO2_L`)
- Sipariş Nedeni (varsa): `.../cmbVBAK-AUGRU` veya Başlık -> Satış (`okcd = '=KOPF'`) ekranında `VBAK-AUGRU`
- Başlık Detay Ekranına Geçiş: `okcd = '=KOPF'` (Geri dönüş: `F3` / `sendVKey(3)`)

## 4. Kalem Tablosu (`tblSAPMV45ATCTRL_U_ERF_AUFTRAG`)
- Malzeme: `RV45A-MABNR` | Miktar: `RV45A-KWMENG` | Ölçü Birimi: `VBAP-VRKME`
- İlk Teslim Tarihi: `RV45A-ETDAT` | Üst Kalem: `VBAP-UEPOS` | Kalem Tipi: `VBAP-PSTYV`
- Üretim Yeri: `VBAP-WERKS` | Sevkiyat Noktası: `VBAP-VSTEL` | Depo Yeri: `VBAP-LGORT`
- Birim Fiyat (Tutar): `KOMV-KBETR` / `RV45A-KBETR` | Para Birimi: `KOMV-WAERS`
- PYP Öğesi: `VBAP-PS_PSP_PNR` / `COBL-PS_POSID` | Kar Merkezi: `VBAP-PRCTR`

## 5. KKP CANLI SAP Eksiklik Günlüğü (KAYDETMEDEN Kontrol & Tamamlama!)
- **ÖNEMLİ UYARI**: `okcd` alanına ASLA `=AUFB` veya `=KAUF` YAZMAYIN (`E · V0104: Talep edilen işlev burada kullanılamaz` hatası verir)!
- **Doğru Açma Yöntemi**: Üst menü `wnd[0]/mbar/menu[1]` (`Düzenle`) altındaki `'Eksiklik günlüğü'` öğesini `.select()` ile seçin veya `Ctrl+F8` (`session.findById('wnd[0]').sendVKey(32)`) gönderin!
- Durum çubuğunda `'Belge tamamlandı'` yazıyorsa eksiklik yoktur.
- Eksiklik varsa `'Yarat Standart Satış: Eksiklik günlüğü'` ekranındaki `GuiTableControl` 3 kolondan oluşur: `Kalem` | `Kısa tanım` | `Eksik veriler`.
- **ASELSAN KKP CANLI Başlık Eksiklik Günlüğünde Çıkan 8 Tipik Alan**:
  1. `Son Kullanıcı Müşt.` | `Müşteri` -> `talep['sonKullanici']` (kod ise direkt yazılır; firma adı ise `resolve_customer_via_f4`, boşsa `sv_code`)
  2. `Aselsan sözleşme no` -> `talep['aselsanSozlesmeNo']` (örn: `'SS'`, `'SOZ-...'`)
  3. `S.Ö. CRM Belge No` -> `talep['crmTeklifNo']` (örn: `'QUO-...'`, `'CAAAAA'`)
  4. `Fatura tipi` -> `talep['faturaTipi']` (örn: `'M'`, `'D'`)
  5. `Orjinal sözleşme tutarı` -> `talep['orijinalSozlesmeTutari']`
  6. `Sözleşme başlangıcı` -> `talep['sozlesmeBaslangic']`
  7. `Sözleşme bitiş trh.` -> `talep['sozlesmeBitis']`
  8. `Szl.imza tarihi` -> `talep['sozlesmeImzaTarihi']`
- Satır seçilip `wnd[0]/tbar[1]` içindeki `'Verileri tamamla'` butonuna (veya `F2` / `sendVKey(2)`) basıldığında SAP ilgili alana odaklanır (`session.ActiveWindow.GuiFocus`); değer yazılıp `'Sonraki veri'` (`F5`) veya `Enter` ile günlüğe dönülür ve iş bitince `F3` (`sendVKey(3)`) ile Genel Bakış'a geçilir (ASLA Ctrl+S basılmaz!).";

    private static long? Long(JsonObject o, string k)
    {
        if (!o.TryGetPropertyValue(k, out var n) || n == null) return null;
        if (n is JsonValue v)
        {
            if (v.TryGetValue<long>(out var l)) return l;
            if (v.TryGetValue<int>(out var i)) return i;
            if (v.TryGetValue<string>(out var s) && long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var ls)) return ls;
        }
        return null;
    }

    private static int? Int(JsonObject o, string k) => Long(o, k) is { } l ? (int)l : null;
}
