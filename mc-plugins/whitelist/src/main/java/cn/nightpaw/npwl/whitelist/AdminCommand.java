package cn.nightpaw.npwl.whitelist;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import org.bukkit.Bukkit;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabCompleter;
import org.bukkit.entity.Player;

/**
 * /fl 管理命令。
 *
 * 设计上刻意做得"能在控制台用"：账号站挂了、玩家进不来的时候，
 * 服主最方便的就是打开 MCSManager 的实例控制台敲 /fl allow 名字。
 */
public final class AdminCommand implements CommandExecutor, TabCompleter {

    private static final int PAGE_SIZE = 20;
    private static final List<String> SUBCOMMANDS = Arrays.asList(
            "status", "sync", "list", "allow", "deny", "unallow", "undeny", "reload", "help");

    private static final String PREFIX = "&8[&bNPWL&8] &r";

    private final WhitelistPlugin plugin;

    public AdminCommand(WhitelistPlugin plugin) {
        this.plugin = plugin;
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (args.length == 0) {
            help(sender);
            return true;
        }
        String sub = args[0].toLowerCase(Locale.ROOT);
        switch (sub) {
            case "status":
                status(sender);
                return true;
            case "sync":
                sync(sender);
                return true;
            case "list":
                list(sender, args.length > 1 ? args[1] : "1");
                return true;
            case "allow":
            case "deny":
            case "unallow":
            case "undeny":
                manual(sender, sub, args);
                return true;
            case "reload":
                plugin.reloadAll();
                send(sender, "&a配置已重新加载（同步任务已重排）");
                return true;
            case "help":
            default:
                help(sender);
                return true;
        }
    }

    private void help(CommandSender sender) {
        send(sender, "&b&lNPWL白名单 命令");
        send(sender, "&f/fl status &7— 同步状态、名单人数、最近错误");
        send(sender, "&f/fl sync &7— 立刻向账号站拉一次名单");
        send(sender, "&f/fl list [页码] &7— 看看当前名单里都有谁");
        send(sender, "&f/fl allow &e<名字> &7— 临时放行（网站挂了也能进）");
        send(sender, "&f/fl unallow &e<名字> &7— 取消临时放行");
        send(sender, "&f/fl deny &e<名字> &7— 临时封禁（哪怕网站里有他）");
        send(sender, "&f/fl undeny &e<名字> &7— 取消临时封禁");
        send(sender, "&f/fl reload &7— 重读 config.yml");
    }

    private void status(CommandSender sender) {
        WhitelistPlugin.RunState state = plugin.state();
        WhitelistPlugin.SyncStatus status = plugin.syncStatus();
        WhitelistCache cache = state.cache();

        send(sender, "&b&lNPWL白名单 &7状态");
        send(sender, "&7账号站：&f" + state.config().siteUrl);

        if (state.disabled()) {
            send(sender, "&c插件未启用：&fconfig.yml 里的 site.url / site.api-key 没配好，"
                    + "现在所有人都会被挡在门外。配好后 /fl reload 即可。");
        } else if (status.lastSuccessMillis == 0L) {
            send(sender, "&c还没成功同步过" + (status.syncing ? "&7（正在同步…）" : ""));
            if (status.lastError != null) {
                send(sender, "&c原因：&f" + status.lastError);
            }
        } else {
            long ageSeconds = Math.max(0L, (System.currentTimeMillis() - status.lastSuccessMillis) / 1000L);
            String suffix = status.syncing ? "&7（正在同步…）" : "";
            send(sender, "&7上次同步：&f" + humanAge(ageSeconds) + "前" + suffix);
            if (status.lastError != null) {
                send(sender, "&e最近一次失败：&f" + status.lastError);
            }
        }

        send(sender, "&7本地名单：&f" + cache.remoteCount() + " 人"
                + "   &7手动放行：&f" + cache.manualAllowCount()
                + "   &7手动封禁：&f" + cache.manualDenyCount());
        String rev = plugin.lastRev();
        send(sender, "&7名单版本：&f" + (rev == null ? "还没同步过" : rev)
                + "   &7同步间隔：&f" + state.config().syncIntervalSeconds + " 秒");
        send(sender, "&7登录即时查询：&f" + (state.config().checkOnJoin ? "开" : "关")
                + "   &7保留上次名单：&f" + (state.config().keepLastKnownList ? "是" : "否"));
        if (!state.config().keepLastKnownList) {
            send(sender, "&e提示：keep-last-known-list=false，账号站一挂，老玩家也会进不来");
        }
    }

    private void sync(CommandSender sender) {
        WhitelistPlugin.RunState state = plugin.state();
        if (state.disabled()) {
            send(sender, "&c插件未启用（config.yml 的 site.url / site.api-key 没配好），没法同步");
            return;
        }
        send(sender, "&7正在向账号站拉取名单…");
        plugin.syncAsync(true, status -> {
            if (status.lastError == null) {
                send(sender, "&a同步完成，当前名单 &f" + status.remoteCount + " &a人");
            } else {
                send(sender, "&c同步失败：&f" + status.lastError);
                send(sender, "&7（已保留上一次成功拉到的名单，老玩家照常能进）");
            }
        });
    }

    private void list(CommandSender sender, String pageArg) {
        List<String> names = plugin.cache().remoteNames();
        if (names.isEmpty()) {
            send(sender, "&7名单是空的。还没同步过的话先 /fl sync；账号站上也没人绑定的话就是真的没人。");
            return;
        }
        int pages = (names.size() + PAGE_SIZE - 1) / PAGE_SIZE;
        int page = parsePage(pageArg, pages);
        int from = (page - 1) * PAGE_SIZE;
        int to = Math.min(names.size(), from + PAGE_SIZE);

        send(sender, "&b&lNPWL白名单 &7第 " + page + "/" + pages + " 页（共 " + names.size() + " 人）");
        StringBuilder line = new StringBuilder("&f");
        for (int i = from; i < to; i++) {
            line.append(names.get(i));
            if (i < to - 1) {
                line.append("&7, &f");
            }
        }
        send(sender, line.toString());

        List<String> manualAllow = plugin.cache().manualAllowNames();
        List<String> manualDeny = plugin.cache().manualDenyNames();
        if (!manualAllow.isEmpty()) {
            send(sender, "&a手动放行：&f" + String.join(", ", manualAllow));
        }
        if (!manualDeny.isEmpty()) {
            send(sender, "&c手动封禁：&f" + String.join(", ", manualDeny));
        }
    }

    private void manual(CommandSender sender, String action, String[] args) {
        if (args.length < 2) {
            send(sender, "&c用法：/fl " + action + " <玩家名>");
            return;
        }
        String name = args[1].trim();
        if (!WhitelistCache.isValidName(name)) {
            send(sender, "&c名字不合法：只允许字母、数字、下划线，长度 1-16");
            return;
        }

        WhitelistCache cache = plugin.cache();
        boolean changed;
        String successText;
        String unchangedText;

        switch (action) {
            case "allow":
                changed = cache.addManualAllow(name);
                successText = "&a已把 &f" + name + " &a加入手动放行名单（立即生效，不依赖账号站）";
                unchangedText = "&e" + name + " 本来就在手动放行名单里";
                break;
            case "unallow":
                changed = cache.removeManualAllow(name);
                successText = "&a已把 &f" + name + " &a移出手动放行名单";
                unchangedText = "&e" + name + " 不在手动放行名单里";
                break;
            case "deny":
                changed = cache.addManualDeny(name);
                successText = "&a已把 &f" + name + " &a加入手动封禁名单（他就算在账号站里也进不来）";
                unchangedText = "&e" + name + " 本来就在手动封禁名单里";
                break;
            case "undeny":
                changed = cache.removeManualDeny(name);
                successText = "&a已把 &f" + name + " &a移出手动封禁名单";
                unchangedText = "&e" + name + " 不在手动封禁名单里";
                break;
            default:
                return;
        }

        plugin.saveManualLists();
        send(sender, changed ? successText : unchangedText);
        if (changed && sender instanceof Player && (action.equals("deny"))) {
            Player online = Bukkit.getPlayerExact(name);
            if (online != null && online.isOnline()) {
                // 用 Bukkit 的 kickPlayer(String)（Paper 也认），避免依赖 Adventure。
                // 新版 Paper 给这个方法标了 deprecated，未来可能移除；真移除也只是"没立刻踢下线"，
                // 下次登录照样被拦，所以这里用 try/catch 兜一下。
                try {
                    online.kickPlayer(Messages.colored("&c&l你被管理员移出了白名单"));
                } catch (Throwable t) {
                    plugin.getLogger().warning("立即踢下线的接口不可用（不影响封禁本身，下次登录会被拦）：" + t);
                }
            }
        }
    }

    private static int parsePage(String arg, int pages) {
        try {
            int page = Integer.parseInt(arg.trim());
            return Math.max(1, Math.min(pages, page));
        } catch (NumberFormatException e) {
            return 1;
        }
    }

    private static String humanAge(long seconds) {
        if (seconds < 60) {
            return seconds + " 秒";
        }
        if (seconds < 3600) {
            return (seconds / 60) + " 分钟";
        }
        if (seconds < 86400) {
            return (seconds / 3600) + " 小时";
        }
        return (seconds / 86400) + " 天";
    }

    private static void send(CommandSender sender, String legacyText) {
        // 用 Bukkit 的 String 版 sendMessage（Paper 也认），避免依赖 Adventure
        sender.sendMessage(Messages.colored(PREFIX + legacyText));
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command command, String alias, String[] args) {
        if (args.length == 1) {
            List<String> out = new ArrayList<>();
            String prefix = args[0].toLowerCase(Locale.ROOT);
            for (String sub : SUBCOMMANDS) {
                if (sub.startsWith(prefix)) {
                    out.add(sub);
                }
            }
            return out;
        }
        if (args.length == 2) {
            String sub = args[0].toLowerCase(Locale.ROOT);
            if (sub.equals("allow") || sub.equals("deny") || sub.equals("unallow") || sub.equals("undeny")) {
                List<String> out = new ArrayList<>();
                String prefix = args[1].toLowerCase(Locale.ROOT);
                for (Player player : Bukkit.getOnlinePlayers()) {
                    if (player.getName().toLowerCase(Locale.ROOT).startsWith(prefix)) {
                        out.add(player.getName());
                    }
                }
                return out;
            }
            if (sub.equals("list")) {
                return Arrays.asList("1", "2", "3");
            }
        }
        return new ArrayList<>();
    }
}
