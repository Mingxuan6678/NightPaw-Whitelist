package cn.nightpaw.npwl.whitelist;

import org.bukkit.ChatColor;

/**
 * 给玩家/控制台看的文案。
 *
 * 这里刻意只用 Bukkit 自带的 ChatColor（&amp; 颜色码），不用 Paper 的 Adventure 组件：
 * Adventure 是 Paper 才打包进服务端的类，用了它这个 jar 在 Spigot / CraftBukkit 上会直接
 * NoClassDefFoundError。只用 Bukkit API 的话，同一个 jar 到处都能跑。
 */
public final class Messages {

    private final String siteUrl;
    private final String deniedTemplate;
    private final String deniedSiteDownTemplate;
    private final String deniedManualTemplate;

    Messages(PluginConfig config) {
        this.siteUrl = config.siteUrl;
        this.deniedTemplate = config.msgDenied;
        this.deniedSiteDownTemplate = config.msgDeniedSiteDown;
        this.deniedManualTemplate = config.msgDeniedManual;
    }

    /** 网站明确告诉过我们"这人没绑定" */
    public String denied(String playerName, String siteReason) {
        return render(deniedTemplate, playerName, siteReason);
    }

    /** 连不上网站，本地也没有这个人 */
    public String deniedSiteDown(String playerName, String detail) {
        return render(deniedSiteDownTemplate, playerName, detail);
    }

    /** 被管理员手动挡掉 */
    public String deniedManual(String playerName) {
        return render(deniedManualTemplate, playerName, null);
    }

    /** 把 & 颜色代码转成 Minecraft 客户端认识的 § 代码（管理员命令/控制台提示用） */
    public static String colored(String legacyText) {
        if (legacyText == null) {
            return "";
        }
        return ChatColor.translateAlternateColorCodes('&', legacyText);
    }

    private String render(String template, String playerName, String reason) {
        String text = template == null ? "" : template;
        text = text.replace("%player%", playerName == null ? "" : playerName);
        text = text.replace("%url%", siteUrl);
        text = text.replace("%reason%", reason == null || reason.isEmpty() ? "" : reason);
        // 配置里偶尔会有人写 \n 想表达换行，顺手兼容一下
        text = text.replace("\\n", "\n");
        return colored(text);
    }
}
