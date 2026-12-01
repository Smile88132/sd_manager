using System.IO.Compression;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Dapper;
using Npgsql;

namespace SdKontrol.API.Services;

/// <summary>
/// SD Kontrol için bağımsız AI servisi.
/// Önce .env (AI_API_KEY vb.), boşsa aynı veritabanındaki SysJsonConfigs (Core/ai_config) veya ../backend/JSON/Core/ai_config.json üzerinden çalışır.
/// </summary>
public sealed class SdAiService
{
    private readonly EnvConfig _env;
    private readonly HttpClient _http;
    private readonly ILogger<SdAiService> _logger;

    public SdAiService(EnvConfig env, HttpClient http, ILogger<SdAiService> logger)
    {
        _env = env;
        _http = http;
        _http.Timeout = TimeSpan.FromSeconds(Math.Max(300, env.LlmSuiteTimeoutSec));
        _logger = logger;
    }

    private sealed record RuntimeAi(string Provider, string ApiUrl, string ApiKey, string Model);

    private async Task<RuntimeAi?> ResolveConfigAsync()
    {
        if (!string.IsNullOrWhiteSpace(_env.AiApiKey))
        {
            return new RuntimeAi(
                string.IsNullOrWhiteSpace(_env.AiProvider) ? "OpenAI" : _env.AiProvider,
                string.IsNullOrWhiteSpace(_env.AiApiUrl) ? "https://api.openai.com/v1" : _env.AiApiUrl,
                _env.AiApiKey,
                string.IsNullOrWhiteSpace(_env.AiModel) ? "gpt-4o-mini" : _env.AiModel
            );
        }

        // 1) Aynı PostgreSQL içindeki Kokpit SysJsonConfigs tablosunu dene (salt okunur)
        try
        {
            await using var conn = new NpgsqlConnection(_env.ConnectionString);
            await conn.OpenAsync();
            var json = await conn.ExecuteScalarAsync<string?>(@"
                SELECT ""JsonValue"" FROM public.""SysJsonConfigs""
                WHERE ""Category"" = 'Core' AND ""Key"" = 'ai_config'
                LIMIT 1");
            var parsed = ParseKokpitAiJson(json);
            if (parsed != null) return parsed;
        }
        catch { /* Tablo farklı şemada veya erişilemezse yerel dosyaya düş */ }

        // 2) ../backend/JSON/Core/ai_config.json yedeği
        try
        {
            var fallbackFile = Path.GetFullPath(Path.Combine(_env.SdRootDir, "..", "backend", "JSON", "Core", "ai_config.json"));
            if (File.Exists(fallbackFile))
            {
                var parsed = ParseKokpitAiJson(await File.ReadAllTextAsync(fallbackFile));
                if (parsed != null) return parsed;
            }
        }
        catch { }

        return null;
    }

    private static RuntimeAi? ParseKokpitAiJson(string? json)
    {
        if (string.IsNullOrWhiteSpace(json)) return null;
        using var doc = JsonDocument.Parse(json);
        var r = doc.RootElement;
        var key = r.TryGetProperty("apiKey", out var kp) ? kp.GetString() : null;
        if (string.IsNullOrWhiteSpace(key) || key == "sk-dummy-key") return null;
        var provider = r.TryGetProperty("provider", out var pp) ? pp.GetString() ?? "OpenAI" : "OpenAI";
        var url = r.TryGetProperty("apiUrl", out var up) ? up.GetString() ?? "" : "";
        var model = r.TryGetProperty("model", out var mp) ? mp.GetString() ?? "gpt-4o" : "gpt-4o";
        return new RuntimeAi(provider, url, key, model);
    }

    public async Task<(string? yanit, string? model, string? hata)> TamamlaAsync(string systemPrompt, string userPrompt)
    {
        var cfg = await ResolveConfigAsync();
        if (cfg == null)
            return (null, null, "AI yapılandırması bulunamadı. SD/.env dosyasına AI_API_KEY ekleyin veya Kokpit AI ayarlarını kontrol edin.");

        try
        {
            // Google Gemini native API
            bool isGeminiNative = string.IsNullOrWhiteSpace(cfg.ApiUrl) &&
                (cfg.Provider.Contains("Gemini", StringComparison.OrdinalIgnoreCase) || cfg.ApiKey.StartsWith("AIza"));

            if (isGeminiNative)
            {
                var gModel = string.IsNullOrWhiteSpace(cfg.Model) ? "gemini-2.5-flash" : cfg.Model;
                var gUrl = $"https://generativelanguage.googleapis.com/v1beta/models/{gModel}:generateContent?key={cfg.ApiKey}";
                var gPayload = new
                {
                    systemInstruction = new { parts = new[] { new { text = systemPrompt } } },
                    contents = new[] { new { role = "user", parts = new[] { new { text = userPrompt } } } },
                    generationConfig = new { temperature = 0.25, maxOutputTokens = 8192 }
                };
                using var gRes = await _http.PostAsync(gUrl, new StringContent(JsonSerializer.Serialize(gPayload), Encoding.UTF8, "application/json"));
                var gBody = await gRes.Content.ReadAsStringAsync();
                if (!gRes.IsSuccessStatusCode) return (null, gModel, $"Gemini API hatası ({(int)gRes.StatusCode}): {gBody}");
                using var gDoc = JsonDocument.Parse(gBody);
                var gText = ExtractGeminiText(gDoc.RootElement);
                if (string.IsNullOrWhiteSpace(gText))
                    return (null, gModel, "Gemini modeli boş yanıt döndürdü.");
                return (gText, gModel, null);
            }

            // OpenAI / ASELSAN AI (aselixai / vLLM) / OpenRouter / Ollama uyumlu endpoint
            var baseUrl = string.IsNullOrWhiteSpace(cfg.ApiUrl) ? "https://api.openai.com/v1" : cfg.ApiUrl.TrimEnd('/');
            var chatUrl = baseUrl.EndsWith("/chat/completions", StringComparison.OrdinalIgnoreCase)
                ? baseUrl
                : $"{baseUrl}/chat/completions";

            var model = string.IsNullOrWhiteSpace(cfg.Model) ? "gpt-4o-mini" : cfg.Model;
            using var req = new HttpRequestMessage(HttpMethod.Post, chatUrl);
            req.Headers.TryAddWithoutValidation("Authorization", $"Bearer {cfg.ApiKey}");
            // NOT: Reasoning modellerinde (DeepSeek / Qwen3 / gpt-oss-120b) düşük max_tokens sınırı
            // tüm tokenların reasoning_content'e harcanıp message.content = null dönmesine yol açar!
            // max_tokens göndermeyerek sunucunun model kapasitesini tam kullanmasını sağlarız.
            req.Content = new StringContent(JsonSerializer.Serialize(new
            {
                model,
                temperature = 0.25,
                messages = new[]
                {
                    new { role = "system", content = systemPrompt },
                    new { role = "user", content = userPrompt }
                }
            }), Encoding.UTF8, "application/json");

            using var res = await _http.SendAsync(req);
            var body = await res.Content.ReadAsStringAsync();
            if (!res.IsSuccessStatusCode)
                return (null, model, $"AI servis hatası ({(int)res.StatusCode}): {body[..Math.Min(body.Length, 500)]}");

            using var doc = JsonDocument.Parse(body);
            var (ans, finishReason) = ExtractChatCompletionText(doc.RootElement);
            if (string.IsNullOrWhiteSpace(ans))
            {
                var kisaHam = body.Length > 350 ? body[..350] + "…" : body;
                return (
                    null,
                    $"{cfg.Provider}/{model}",
                    $"AI modeli ({model}) boş yanıt döndürdü (finish_reason: {finishReason ?? "bilinmiyor"}). Ham özet: {kisaHam}"
                );
            }

            return (ans, $"{cfg.Provider}/{model}", null);
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "[SD AI] İstek hatası");
            return (null, cfg.Model, ex.Message);
        }
    }

    public static string? ExtractGeminiText(JsonElement root)
    {
        if (!root.TryGetProperty("candidates", out var cands) || cands.ValueKind != JsonValueKind.Array || cands.GetArrayLength() == 0)
            return null;
        if (!cands[0].TryGetProperty("content", out var content) || !content.TryGetProperty("parts", out var parts) || parts.ValueKind != JsonValueKind.Array)
            return null;
        var sb = new StringBuilder();
        foreach (var p in parts.EnumerateArray())
        {
            if (p.TryGetProperty("thought", out var th) && th.ValueKind == JsonValueKind.True) continue;
            if (p.TryGetProperty("text", out var tx) && tx.ValueKind == JsonValueKind.String)
                sb.Append(tx.GetString());
        }
        return CleanThinkTags(sb.ToString());
    }

    public static (string? text, string? finishReason) ExtractChatCompletionText(JsonElement root)
    {
        if (!root.TryGetProperty("choices", out var choices) || choices.ValueKind != JsonValueKind.Array || choices.GetArrayLength() == 0)
            return (null, null);

        var choice = choices[0];
        var finishReason = choice.TryGetProperty("finish_reason", out var fr) && fr.ValueKind == JsonValueKind.String
            ? fr.GetString()
            : null;

        string? contentText = null;
        string? reasoningText = null;

        if (choice.TryGetProperty("message", out var msgEl) && msgEl.ValueKind == JsonValueKind.Object)
        {
            if (msgEl.TryGetProperty("content", out var cp))
            {
                if (cp.ValueKind == JsonValueKind.String)
                {
                    contentText = cp.GetString();
                }
                else if (cp.ValueKind == JsonValueKind.Array)
                {
                    var textParts = new List<string>();
                    var reasonParts = new List<string>();
                    foreach (var item in cp.EnumerateArray())
                    {
                        if (item.ValueKind == JsonValueKind.String)
                        {
                            var sv = item.GetString();
                            if (!string.IsNullOrWhiteSpace(sv)) textParts.Add(sv);
                            continue;
                        }
                        if (item.ValueKind != JsonValueKind.Object) continue;
                        var partType = item.TryGetProperty("type", out var tp) && tp.ValueKind == JsonValueKind.String ? tp.GetString() ?? "" : "";
                        var partTxt = item.TryGetProperty("text", out var txp) && txp.ValueKind == JsonValueKind.String
                            ? txp.GetString()
                            : (item.TryGetProperty("content", out var cxp) && cxp.ValueKind == JsonValueKind.String ? cxp.GetString() : null);
                        if (string.IsNullOrWhiteSpace(partTxt)) continue;
                        if (partType.Contains("reason", StringComparison.OrdinalIgnoreCase) || partType.Contains("think", StringComparison.OrdinalIgnoreCase))
                            reasonParts.Add(partTxt);
                        else
                            textParts.Add(partTxt);
                    }
                    if (textParts.Count > 0) contentText = string.Join("\n", textParts);
                    if (reasonParts.Count > 0) reasoningText = string.Join("\n", reasonParts);
                }
            }

            // vLLM / DeepSeek / GPT-OSS / Qwen3 reasoning alanları (content null geldiyse yedek olarak oku)
            foreach (var rKey in new[] { "reasoning_content", "reasoning", "thought" })
            {
                if (!string.IsNullOrWhiteSpace(reasoningText)) break;
                if (msgEl.TryGetProperty(rKey, out var rp) && rp.ValueKind == JsonValueKind.String)
                    reasoningText = rp.GetString();
            }
        }
        else if (choice.TryGetProperty("text", out var tp) && tp.ValueKind == JsonValueKind.String)
        {
            contentText = tp.GetString();
        }

        var cleaned = CleanThinkTags(contentText);
        if (!string.IsNullOrWhiteSpace(cleaned))
            return (cleaned, finishReason);

        // Model tüm çıktısını reasoning_content içine yazıp content=null bıraktıysa çökme; düşünce çıktısını anlaşılır notla sun
        var cleanedReasoning = CleanThinkTags(reasoningText);
        if (!string.IsNullOrWhiteSpace(cleanedReasoning))
        {
            var prefix = finishReason == "length"
                ? "> ⚠️ **Not:** Seçili akıl yürütme (reasoning) modeli token sınırına ulaştığı için nihai özet yerine modelin analiz notları aşağıda gösterilmiştir:\n\n"
                : "";
            return (prefix + cleanedReasoning, finishReason);
        }

        return (null, finishReason);
    }

    private static string? CleanThinkTags(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return null;
        // Kapanmış <think>...</think> bloklarını temizle
        var stripped = Regex.Replace(raw, @"<think>[\s\S]*?</think>", "", RegexOptions.IgnoreCase).Trim();
        if (!string.IsNullOrWhiteSpace(stripped))
            return stripped;

        // Eğer kapanmamış tek bir <think> varsa (token sınırında kesildiyse), etiketi kaldırıp kalan metni koru
        var fallback = Regex.Replace(raw, @"</?think>", "", RegexOptions.IgnoreCase).Trim();
        return string.IsNullOrWhiteSpace(fallback) ? null : fallback;
    }

    /// <summary>.docx veya .txt dosyasından düz metin çıkarır (Sözleşme ↔ Talep kıyaslaması için).</summary>
    public static string BelgedenMetinCikar(Stream stream, string dosyaAdi)
    {
        var ext = Path.GetExtension(dosyaAdi).ToLowerInvariant();
        if (ext == ".docx")
        {
            using var zip = new ZipArchive(stream, ZipArchiveMode.Read, leaveOpen: true);
            var entry = zip.GetEntry("word/document.xml") ?? throw new InvalidOperationException("Geçerli bir Word (.docx) belgesi değil.");
            using var sr = new StreamReader(entry.Open(), Encoding.UTF8);
            var xml = sr.ReadToEnd();
            var sb = new StringBuilder();
            foreach (Match pm in Regex.Matches(xml, @"<w:p[ >].*?</w:p>", RegexOptions.Singleline))
            {
                var line = string.Concat(Regex.Matches(pm.Value, @"<w:t[^>]*>(.*?)</w:t>", RegexOptions.Singleline).Select(m => System.Net.WebUtility.HtmlDecode(m.Groups[1].Value)));
                if (!string.IsNullOrWhiteSpace(line)) sb.AppendLine(line.Trim());
            }
            return sb.ToString();
        }
        using var reader = new StreamReader(stream, Encoding.UTF8, detectEncodingFromByteOrderMarks: true, leaveOpen: true);
        return reader.ReadToEnd();
    }
}
