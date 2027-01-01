package cn.nightpaw.npwl.neoforge;

import net.minecraft.network.chat.Component;

/** 玩家与命令提示文案；占位符规则与 Bukkit 插件版一致。 */
public final class ModMessages {

    private final String siteUrl;
    private final String deniedTemplate;
    private final String deniedSiteDownTemplate;
    private final String deniedManualTemplate;

    ModMessages(NeoForgeConfig config) {
        this.siteUrl = config.siteUrl;
        this.deniedTemplate = config.msgDenied;
        this.deniedSiteDownTemplate = config.msgDeniedSiteDown;
        this.deniedManualTemplate = config.msgDeniedManual;
    }

    public Component denied(String playerName, String siteReason) {
        return render(deniedTemplate, playerName, siteReason);
    }

    public Component deniedSiteDown(String playerName, String detail) {
        return render(deniedSiteDownTemplate, playerName, detail);
    }

    public Component deniedManual(String playerName) {
        return render(deniedManualTemplate, playerName, null);
    }

    private Component render(String template, String playerName, String reason) {
        String text = template == null ? "" : template;
        text = text.replace("%player%", playerName == null ? "" : playerName);
        text = text.replace("%url%", siteUrl);
        text = text.replace("%reason%", reason == null ? "" : reason);
        text = text.replace("\\n", "\n");
        return LegacyText.colored(text);
    }
}
