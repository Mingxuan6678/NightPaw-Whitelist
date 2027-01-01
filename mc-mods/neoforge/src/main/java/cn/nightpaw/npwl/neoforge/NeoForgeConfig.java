package cn.nightpaw.npwl.neoforge;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import net.neoforged.neoforge.common.ModConfigSpec;

/**
 * NeoForge 配置（config/npwlwhitelist-common.toml）。
 *
 * 与 Bukkit 插件使用相同的配置项名称和校验规则，但改成 NeoForge 原生的 TOML。
 * 每次构建 RunState 都重新读取当前值，因此 /fl reload 可以立即应用改动。
 */
public final class NeoForgeConfig {

    public static final ModConfigSpec SPEC;
    public static final ModConfigSpec.ConfigValue<String> SITE_URL;
    public static final ModConfigSpec.ConfigValue<String> API_KEY;
    public static final ModConfigSpec.ConfigValue<Integer> TIMEOUT_SECONDS;
    public static final ModConfigSpec.ConfigValue<Boolean> ALLOW_INSECURE_HTTP;
    public static final ModConfigSpec.ConfigValue<String> SERVER_NAME;
    public static final ModConfigSpec.ConfigValue<Integer> SYNC_INTERVAL_SECONDS;
    public static final ModConfigSpec.ConfigValue<Boolean> SYNC_ON_STARTUP;
    public static final ModConfigSpec.ConfigValue<Integer> RETRY_SECONDS;
    public static final ModConfigSpec.ConfigValue<Boolean> CHECK_ON_JOIN;
    public static final ModConfigSpec.ConfigValue<Boolean> KEEP_LAST_KNOWN_LIST;
    public static final ModConfigSpec.ConfigValue<Boolean> ALLOW_WHEN_EMPTY;
    public static final ModConfigSpec.ConfigValue<String> MSG_DENIED;
    public static final ModConfigSpec.ConfigValue<String> MSG_DENIED_SITE_DOWN;
    public static final ModConfigSpec.ConfigValue<String> MSG_DENIED_MANUAL;

    static {
        ModConfigSpec.Builder builder = new ModConfigSpec.Builder();

        SITE_URL = builder
                .comment("账号站地址，例如 https://account.example.com；不要以斜杠结尾。")
                .define("site.url", "https://account.example.com");
        API_KEY = builder
                .comment("账号站 .env 里的 PLUGIN_API_KEY。留空时所有人都会被挡在门外。")
                .define("site.api-key", "");
        TIMEOUT_SECONDS = builder
                .comment("单次 HTTP 请求超时（秒），范围 1-60。")
                .defineInRange("site.timeout-seconds", 5, 1, 60);
        ALLOW_INSECURE_HTTP = builder
                .comment("是否允许 http:// 明文地址，仅本机调试时打开。")
                .define("site.allow-insecure-http", false);
        SERVER_NAME = builder
                .comment("插件心跳里显示的服务器名；留空则使用服务端名称。")
                .define("site.server-name", "");

        SYNC_INTERVAL_SECONDS = builder
                .comment("定时同步间隔（秒），范围 10-3600。")
                .defineInRange("sync.interval-seconds", 60, 10, 3600);
        SYNC_ON_STARTUP = builder
                .comment("服务端启动时是否立即同步一次。")
                .define("sync.on-startup", true);
        RETRY_SECONDS = builder
                .comment("同步失败后多少秒重试，范围 5-600。")
                .defineInRange("sync.retry-seconds", 15, 5, 600);

        CHECK_ON_JOIN = builder
                .comment("本地名单没有玩家时，是否立即向账号站查询一次。")
                .define("join.check-on-join", true);
        KEEP_LAST_KNOWN_LIST = builder
                .comment("是否把上次同步成功的名单保存到磁盘，供账号站故障时继续放行。")
                .define("join.keep-last-known-list", true);
        ALLOW_WHEN_EMPTY = builder
                .comment("本地名单为空且连不上账号站时，是否临时放行所有人（不推荐）。")
                .define("join.allow-when-empty", false);

        MSG_DENIED = builder
                .comment("玩家未绑定时的提示。支持 & 颜色代码、%player%、%url%、%reason%；多行文本用 \\n 换行。")
                .define("messages.denied", "&c&l你还没有开通白名单\n&r&7请先到 &b%url% &7绑定你的 MC ID\n&7绑定后一般 1 分钟内生效，可以直接重新进服");
        MSG_DENIED_SITE_DOWN = builder
                .comment("账号站连不上且本地没有这个玩家时的提示。")
                .define("messages.denied-site-down", "&c&l暂时连不上账号站\n&r&7你的名字也不在本地名单里，所以这次没让你进来\n&7请稍后再试，或者联系服主用 /fl allow 临时放行");
        MSG_DENIED_MANUAL = builder
                .comment("被 /fl deny 手动挡掉时的提示。")
                .define("messages.denied-manual", "&c&l你被管理员移出了白名单\n&r&7如有疑问请联系服主");

        SPEC = builder.build();
    }

    private final List<String> problems = new ArrayList<>();

    public final String siteUrl;
    public final String apiKey;
    public final int timeoutSeconds;
    public final boolean allowInsecureHttp;
    public final boolean syncOnStartup;
    public final int syncIntervalSeconds;
    public final int retrySeconds;
    public final boolean checkOnJoin;
    public final boolean keepLastKnownList;
    public final boolean allowWhenEmpty;
    public final String serverName;
    public final String msgDenied;
    public final String msgDeniedSiteDown;
    public final String msgDeniedManual;

    private NeoForgeConfig() {
        this.siteUrl = clean(SITE_URL.get());
        this.apiKey = clean(API_KEY.get());
        this.timeoutSeconds = clamp(TIMEOUT_SECONDS.get(), 1, 60);
        this.allowInsecureHttp = Boolean.TRUE.equals(ALLOW_INSECURE_HTTP.get());
        this.serverName = clean(SERVER_NAME.get());
        this.syncIntervalSeconds = clamp(SYNC_INTERVAL_SECONDS.get(), 10, 3600);
        this.syncOnStartup = Boolean.TRUE.equals(SYNC_ON_STARTUP.get());
        this.retrySeconds = clamp(RETRY_SECONDS.get(), 5, 600);
        this.checkOnJoin = Boolean.TRUE.equals(CHECK_ON_JOIN.get());
        this.keepLastKnownList = Boolean.TRUE.equals(KEEP_LAST_KNOWN_LIST.get());
        this.allowWhenEmpty = Boolean.TRUE.equals(ALLOW_WHEN_EMPTY.get());
        this.msgDenied = clean(MSG_DENIED.get());
        this.msgDeniedSiteDown = clean(MSG_DENIED_SITE_DOWN.get());
        this.msgDeniedManual = clean(MSG_DENIED_MANUAL.get());

        if (siteUrl.isEmpty()) {
            problems.add("site.url 没填，Mod 没法工作");
        } else if (!siteUrl.startsWith("https://") && !siteUrl.startsWith("http://")) {
            problems.add("site.url 要写成完整地址，比如 https://account.example.com（现在写的是 " + siteUrl + "）");
        }
        if (apiKey.isEmpty()) {
            problems.add("site.api-key 没填——Mod 会把所有人挡在门外。"
                    + "去网站 .env 里找 PLUGIN_API_KEY，填到 config/npwlwhitelist-common.toml 的 site.api-key");
        } else if (apiKey.length() < 16) {
            problems.add("site.api-key 只有 " + apiKey.length() + " 位，网站会拒绝这么短的 Key（至少 16 位）");
        }
        if (siteUrl.startsWith("http://") && !allowInsecureHttp) {
            problems.add("site.url 是 http 明文，但 site.allow-insecure-http 是 false。"
                    + "线上必须用 https；只在本机调试时才可以打开这个开关");
        }
        if (!checkOnJoin && !syncOnStartup && syncIntervalSeconds > 60) {
            problems.add("join.check-on-join 和 sync.on-startup 都关了，同步间隔又很长，"
                    + "新绑定的玩家可能要等很久才能进服");
        }
    }

    public static NeoForgeConfig load() {
        return new NeoForgeConfig();
    }

    public List<String> problems() {
        return Collections.unmodifiableList(problems);
    }

    private static String clean(String raw) {
        return raw == null ? "" : raw.trim();
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }
}
