package cn.nightpaw.npwl.whitelist;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import org.bukkit.configuration.file.FileConfiguration;

/**
 * config.yml 的类型化包装。
 *
 * 为什么要包一层：直接到处 getString() 的话，配置项名打错一个字就会得到一个 null，
 * 然后在某个深夜的登录线程里抛 NPE——这里一次性读出来、顺手校验，启动时就把问题吵出来。
 */
public final class PluginConfig {

    /** 装载/校验时发现的问题，插件启动时会打到控制台 */
    private final List<String> problems = new ArrayList<>();

    public final String siteUrl;
    public final String apiKey;
    public final int timeoutSeconds;
    public final int syncIntervalSeconds;
    public final int retrySeconds;
    public final boolean allowInsecureHttp;
    public final boolean syncOnStartup;
    public final boolean checkOnJoin;
    public final boolean keepLastKnownList;
    public final boolean allowWhenEmpty;

    public final String msgDenied;
    public final String msgDeniedSiteDown;
    public final String msgDeniedManual;

    private PluginConfig(FileConfiguration cfg) {
        // 注意 config.yml 里的注释行：getString 不受影响，但如果值后面跟了 # 注释，
        // 用户可能拿到 "https://... # 这是注释" 这种脏值，所以读出来要先 trim。
        this.siteUrl = clean(cfg.getString("site.url", "https://account.example.com"));
        this.apiKey = clean(cfg.getString("site.api-key", ""));
        this.timeoutSeconds = clamp(cfg.getInt("site.timeout-seconds", 5), 1, 60);
        this.allowInsecureHttp = cfg.getBoolean("site.allow-insecure-http", false);

        this.syncIntervalSeconds = clamp(cfg.getInt("sync.interval-seconds", 60), 10, 3600);
        this.syncOnStartup = cfg.getBoolean("sync.on-startup", true);
        this.retrySeconds = clamp(cfg.getInt("sync.retry-seconds", 15), 5, 600);

        this.checkOnJoin = cfg.getBoolean("join.check-on-join", true);
        this.keepLastKnownList = cfg.getBoolean("join.keep-last-known-list", true);
        this.allowWhenEmpty = cfg.getBoolean("join.allow-when-empty", false);

        this.msgDenied = clean(cfg.getString("messages.denied",
                "&c&l你还没有开通白名单\n&r&7请先到 &b%url% &7绑定你的 MC ID"));
        this.msgDeniedSiteDown = clean(cfg.getString("messages.denied-site-down",
                "&c&l暂时连不上账号站\n&r&7请稍后再试，或联系服主"));
        this.msgDeniedManual = clean(cfg.getString("messages.denied-manual",
                "&c&l你被管理员移出了白名单"));

        validate();
    }

    public static PluginConfig load(FileConfiguration cfg) {
        return new PluginConfig(cfg);
    }

    public List<String> problems() {
        return Collections.unmodifiableList(problems);
    }

    private void validate() {
        if (siteUrl.isEmpty()) {
            problems.add("site.url 没填，插件没法工作");
        } else if (!siteUrl.startsWith("https://") && !siteUrl.startsWith("http://")) {
            problems.add("site.url 要写成完整地址，比如 https://account.example.com（现在写的是 " + siteUrl + "）");
        }

        if (apiKey.isEmpty()) {
            problems.add("site.api-key 没填——插件会把所有人挡在门外。"
                    + "去网站服务器 .env 里找 PLUGIN_API_KEY，抄到 config.yml 的 api-key");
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

    private static String clean(String raw) {
        return raw == null ? "" : raw.trim();
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }
}
