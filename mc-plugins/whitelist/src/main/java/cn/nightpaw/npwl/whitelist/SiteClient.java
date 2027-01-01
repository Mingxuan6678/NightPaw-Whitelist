package cn.nightpaw.npwl.whitelist;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * 和账号站（Flask 那边）说话的那一层。
 *
 * 这一层故意不碰任何 Bukkit / Paper 的类，纯 Java + JDK 自带的 HttpClient：
 * 一来插件启动阶段就能安全调用，二来可以脱离服务端做单元测试。
 *
 * 协议是纯文本（见 docs/plugin-api.md），因为整份协议就三四个字段，
 * 为了它往 jar 里塞一个 JSON 库不值当。
 */
public final class SiteClient {

    /** 一次拉取的结果 */
    public static final class FetchResult {
        public final boolean notModified;   // 服务端说"名单没变"（304）
        public final String etag;
        public final String rev;            // 名单版本号（响应里 # rev=…），用来判断"变没变"
        public final List<String> names;
        public final long generatedAtMillis;

        FetchResult(boolean notModified, String etag, String rev, List<String> names, long generatedAtMillis) {
            this.notModified = notModified;
            this.etag = etag;
            this.rev = rev;
            this.names = names;
            this.generatedAtMillis = generatedAtMillis;
        }
    }

    /** 单个玩家查询的结果 */
    public static final class CheckResult {
        public final boolean allowed;
        public final String canonicalName;  // 网站里存的规范写法（大小写以它为准）
        public final String reason;         // 被拒时给玩家看的原因

        CheckResult(boolean allowed, String canonicalName, String reason) {
            this.allowed = allowed;
            this.canonicalName = canonicalName;
            this.reason = reason;
        }
    }

    /** 网站那边明确返回了错误（4xx/5xx），和"网络连不上"分开处理 */
    public static final class SiteHttpException extends IOException {
        public final int statusCode;

        SiteHttpException(int statusCode, String message) {
            super(message);
            this.statusCode = statusCode;
        }
    }

    private final String baseUrl;
    private final String apiKey;
    private final Duration timeout;
    private final HttpClient http;

    public SiteClient(String baseUrl, String apiKey, int timeoutSeconds) {
        String trimmed = baseUrl == null ? "" : baseUrl.trim();
        while (trimmed.endsWith("/")) {
            trimmed = trimmed.substring(0, trimmed.length() - 1);
        }
        this.baseUrl = trimmed;
        this.apiKey = apiKey == null ? "" : apiKey.trim();
        this.timeout = Duration.ofSeconds(Math.max(1, timeoutSeconds));
        this.http = HttpClient.newBuilder()
                .connectTimeout(this.timeout)
                .followRedirects(HttpClient.Redirect.NORMAL)
                .build();
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** 地址是不是 https（http 只允许本机调试时用，由调用方决定要不要拦） */
    public boolean isHttps() {
        return baseUrl.startsWith("https://");
    }

    /** 地址是不是指向本机 */
    public boolean isLocalhost() {
        String lower = baseUrl.toLowerCase();
        return lower.contains("://127.0.0.1") || lower.contains("://localhost") || lower.contains("://[::1]");
    }

    /** 连通性 + 鉴权自检 */
    public String ping() throws IOException {
        HttpResponse<String> resp = send("/api/plugin/v1/ping", null, null);
        if (resp.statusCode() != 200) {
            throw new SiteHttpException(resp.statusCode(), explainStatus(resp.statusCode()));
        }
        return resp.body().trim();
    }

    /**
     * 拉整张白名单。
     *
     * @param etag 上次拿到的 ETag；传 null 表示要完整内容
     */
    public FetchResult fetchWhitelist(String etag) throws IOException {
        HttpResponse<String> resp = send("/api/plugin/v1/whitelist", null, etag);
        if (resp.statusCode() == 304) {
            return new FetchResult(true, etag, null, Collections.emptyList(), 0L);
        }
        if (resp.statusCode() != 200) {
            throw new SiteHttpException(resp.statusCode(), explainStatus(resp.statusCode()));
        }

        List<String> names = new ArrayList<>();
        long generated = 0L;
        String rev = null;
        for (String raw : resp.body().split("\n")) {
            String line = raw.trim();
            if (line.isEmpty()) {
                continue;
            }
            if (line.startsWith("#")) {
                // 注释行里带着 rev / count / generated：
                // rev 用来判断名单变没变（不依赖代理是否支持 304），generated 给 /fl status 用
                int eq = line.indexOf('=');
                if (eq > 0) {
                    String key = line.substring(1, eq).trim();
                    String value = line.substring(eq + 1).trim();
                    if (key.equals("generated")) {
                        generated = parseIsoMillis(value);
                    } else if (key.equals("rev")) {
                        rev = value;
                    }
                }
                continue;
            }
            names.add(line);
        }

        String newEtag = resp.headers().firstValue("ETag").orElse(null);
        return new FetchResult(false, newEtag, rev, names, generated);
    }

    /** 查单个玩家 */
    public CheckResult check(String playerName) throws IOException {
        String query = "/api/plugin/v1/check?name=" + urlEncode(playerName);
        HttpResponse<String> resp = send(query, null, null);
        if (resp.statusCode() != 200) {
            throw new SiteHttpException(resp.statusCode(), explainStatus(resp.statusCode()));
        }

        String[] lines = resp.body().split("\n", -1);
        String status = lines.length > 0 ? lines[0].trim() : "";
        String second = lines.length > 1 ? lines[1].trim() : "";
        if (status.equalsIgnoreCase("ALLOW")) {
            return new CheckResult(true, second.isEmpty() ? playerName : second, null);
        }
        if (status.equalsIgnoreCase("DENY")) {
            return new CheckResult(false, null, second);
        }
        throw new IOException("网站返回了看不懂的内容: " + status);
    }

    /** 心跳上报（失败不影响放行逻辑，调用方自己吞掉异常） */
    public void heartbeat(String serverName, String pluginVersion, int onlinePlayers) throws IOException {
        String form = "name=" + urlEncode(serverName)
                + "&version=" + urlEncode(pluginVersion)
                + "&online=" + onlinePlayers;
        HttpResponse<String> resp = send("/api/plugin/v1/heartbeat", form, null);
        if (resp.statusCode() != 200) {
            throw new SiteHttpException(resp.statusCode(), explainStatus(resp.statusCode()));
        }
    }

    private HttpResponse<String> send(String pathAndQuery, String formBody, String ifNoneMatch) throws IOException {
        HttpRequest.Builder builder = HttpRequest.newBuilder()
                .uri(URI.create(baseUrl + pathAndQuery))
                .timeout(timeout)
                .header("Authorization", "Bearer " + apiKey)
                .header("Accept", "text/plain")
                .header("User-Agent", "NPWLWhitelist/1.0");

        if (ifNoneMatch != null && !ifNoneMatch.isEmpty()) {
            builder.header("If-None-Match", ifNoneMatch);
        }
        if (formBody != null) {
            builder.header("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
                    .POST(HttpRequest.BodyPublishers.ofString(formBody, StandardCharsets.UTF_8));
        } else {
            builder.GET();
        }

        try {
            return http.send(builder.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("请求被中断", e);
        } catch (IllegalArgumentException e) {
            throw new IOException("网站地址格式不对: " + baseUrl + "（要写成 https://域名）", e);
        }
    }

    /** 把 HTTP 状态码翻译成人话，免得控制台只有一串数字 */
    public static String explainStatus(int status) {
        switch (status) {
            case 400:
                return "网站说请求参数不对（HTTP 400）";
            case 401:
                return "API Key 不对（HTTP 401）——检查网站 .env 里的 PLUGIN_API_KEY 和插件/Mod 配置里的 api-key 是否一致";
            case 403:
                return "网站拒绝了请求（HTTP 403）";
            case 404:
                return "接口不存在（HTTP 404）——网站版本太旧，或者插件/Mod 配置里的 site.url 填错了";
            case 429:
                return "请求太频繁被网站限流了（HTTP 429）";
            case 500:
            case 502:
            case 503:
            case 504:
                return "网站暂时不可用（HTTP " + status + "）——网站没起来或者正在重启";
            default:
                return "网站返回了 HTTP " + status;
        }
    }

    static String urlEncode(String value) {
        try {
            return java.net.URLEncoder.encode(value, "UTF-8");
        } catch (java.io.UnsupportedEncodingException e) {
            return value;
        }
    }

    static long parseIsoMillis(String iso) {
        try {
            return java.time.OffsetDateTime.parse(iso).toInstant().toEpochMilli();
        } catch (RuntimeException ignored) {
            return 0L;
        }
    }
}
