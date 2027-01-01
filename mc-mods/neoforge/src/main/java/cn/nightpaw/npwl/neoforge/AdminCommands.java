package cn.nightpaw.npwl.neoforge;

import cn.nightpaw.npwl.whitelist.WhitelistCache;
import com.mojang.brigadier.CommandDispatcher;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.builder.ArgumentBuilder;
import com.mojang.brigadier.suggestion.Suggestions;
import com.mojang.brigadier.suggestion.SuggestionsBuilder;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CompletableFuture;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

/** /fl 管理命令：控制台和拥有 OP 权限的玩家都可以使用。 */
public final class AdminCommands {

    private static final int PAGE_SIZE = 20;
    private static final String PREFIX = "&8[&bNPWL&8] &r";

    private AdminCommands() {
    }

    public static void register(CommandDispatcher<CommandSourceStack> dispatcher, NpwlNeoForge mod) {
        dispatcher.register(Commands.literal("fl")
                .requires(source -> source.hasPermission(2))
                .executes(context -> {
                    help(context.getSource());
                    return 1;
                })
                .then(Commands.literal("status").executes(context -> {
                    status(context.getSource(), mod);
                    return 1;
                }))
                .then(Commands.literal("sync").executes(context -> {
                    sync(context.getSource(), mod);
                    return 1;
                }))
                .then(Commands.literal("list")
                        .executes(context -> {
                            list(context.getSource(), mod, "1");
                            return 1;
                        })
                        .then(Commands.argument("page", StringArgumentType.word())
                                .executes(context -> {
                                    list(context.getSource(), mod, StringArgumentType.getString(context, "page"));
                                    return 1;
                                })))
                .then(playerCommand("allow", mod))
                .then(playerCommand("deny", mod))
                .then(playerCommand("unallow", mod))
                .then(playerCommand("undeny", mod))
                .then(Commands.literal("reload").executes(context -> {
                    mod.reloadAll();
                    send(context.getSource(), "&a配置已重新加载（同步任务已重排）");
                    return 1;
                }))
                .then(Commands.literal("help").executes(context -> {
                    help(context.getSource());
                    return 1;
                })));
    }

    private static ArgumentBuilder<CommandSourceStack, ?> playerCommand(String action, NpwlNeoForge mod) {
        return Commands.literal(action)
                .then(Commands.argument("player", StringArgumentType.word())
                        .suggests((context, builder) -> suggestPlayers(mod, builder))
                        .executes(context -> {
                            manual(context.getSource(), mod, action, StringArgumentType.getString(context, "player"));
                            return 1;
                        }));
    }

    private static CompletableFuture<Suggestions> suggestPlayers(NpwlNeoForge mod, SuggestionsBuilder builder) {
        String prefix = builder.getRemaining().toLowerCase(Locale.ROOT);
        MinecraftServer server = mod.server();
        if (server != null) {
            for (String name : server.getPlayerNames()) {
                if (name.toLowerCase(Locale.ROOT).startsWith(prefix)) {
                    builder.suggest(name);
                }
            }
        }
        return builder.buildFuture();
    }

    private static void help(CommandSourceStack sender) {
        send(sender, "&b&lNPWL白名单 命令");
        send(sender, "&f/fl status &7— 同步状态、名单人数、最近错误");
        send(sender, "&f/fl sync &7— 立刻向账号站拉一次名单");
        send(sender, "&f/fl list [页码] &7— 看看当前名单里都有谁");
        send(sender, "&f/fl allow &e<名字> &7— 临时放行（网站挂了也能进）");
        send(sender, "&f/fl unallow &e<名字> &7— 取消临时放行");
        send(sender, "&f/fl deny &e<名字> &7— 临时封禁（哪怕网站里有他）");
        send(sender, "&f/fl undeny &e<名字> &7— 取消临时封禁");
        send(sender, "&f/fl reload &7— 重读 config/npwlwhitelist-common.toml");
    }

    private static void status(CommandSourceStack sender, NpwlNeoForge mod) {
        NpwlNeoForge.RunState state = mod.state();
        if (state == null) {
            send(sender, "&cMod 尚未完成初始化，请等服务器启动完成");
            return;
        }
        NpwlNeoForge.SyncStatus status = mod.syncStatus();
        WhitelistCache cache = state.cache();

        send(sender, "&b&lNPWL白名单 &7状态");
        send(sender, "&7账号站：&f" + state.config().siteUrl);
        if (state.disabled()) {
            send(sender, "&cMod 未启用：&fconfig/npwlwhitelist-common.toml 里的 site.url / site.api-key 没配好，"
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
        String rev = mod.lastRev();
        send(sender, "&7名单版本：&f" + (rev == null ? "还没同步过" : rev)
                + "   &7同步间隔：&f" + state.config().syncIntervalSeconds + " 秒");
        send(sender, "&7登录即时查询：&f" + (state.config().checkOnJoin ? "开" : "关")
                + "   &7保留上次名单：&f" + (state.config().keepLastKnownList ? "是" : "否"));
        if (!state.config().keepLastKnownList) {
            send(sender, "&e提示：keep-last-known-list=false，账号站一挂，老玩家也会进不来");
        }
    }

    private static void sync(CommandSourceStack sender, NpwlNeoForge mod) {
        NpwlNeoForge.RunState state = mod.state();
        if (state == null) {
            send(sender, "&cMod 尚未完成初始化，请等服务器启动完成");
            return;
        }
        if (state.disabled()) {
            send(sender, "&cMod 未启用（config/npwlwhitelist-common.toml 的 site.url / site.api-key 没配好），没法同步");
            return;
        }
        send(sender, "&7正在向账号站拉取名单…");
        mod.syncAsync(true, status -> {
            if (status.lastError == null) {
                send(sender, "&a同步完成，当前名单 &f" + status.remoteCount + " &a人");
            } else {
                send(sender, "&c同步失败：&f" + status.lastError);
                send(sender, "&7（已保留上一次成功拉到的名单，老玩家照常能进）");
            }
        });
    }

    private static void list(CommandSourceStack sender, NpwlNeoForge mod, String pageArg) {
        NpwlNeoForge.RunState state = mod.state();
        if (state == null) {
            send(sender, "&cMod 尚未完成初始化，请等服务器启动完成");
            return;
        }
        List<String> names = state.cache().remoteNames();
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

        List<String> manualAllow = state.cache().manualAllowNames();
        List<String> manualDeny = state.cache().manualDenyNames();
        if (!manualAllow.isEmpty()) {
            send(sender, "&a手动放行：&f" + String.join(", ", manualAllow));
        }
        if (!manualDeny.isEmpty()) {
            send(sender, "&c手动封禁：&f" + String.join(", ", manualDeny));
        }
    }

    private static void manual(CommandSourceStack sender, NpwlNeoForge mod, String action, String rawName) {
        NpwlNeoForge.RunState state = mod.state();
        if (state == null) {
            send(sender, "&cMod 尚未完成初始化，请等服务器启动完成");
            return;
        }
        String name = rawName.trim();
        if (!WhitelistCache.isValidName(name)) {
            send(sender, "&c名字不合法：只允许字母、数字、下划线，长度 1-16");
            return;
        }

        WhitelistCache cache = state.cache();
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

        mod.saveManualLists();
        send(sender, changed ? successText : unchangedText);
        if (changed && action.equals("deny")) {
            MinecraftServer server = mod.server();
            ServerPlayer online = server == null ? null : server.getPlayerList().getPlayerByName(name);
            if (online != null) {
                try {
                    online.connection.disconnect(LegacyText.colored("&c&l你被管理员移出了白名单"));
                } catch (Throwable t) {
                    send(sender, "&e玩家当前无法立即踢下线，但下次登录会被拦截：" + t.getMessage());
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

    private static void send(CommandSourceStack sender, String legacyText) {
        sender.sendSystemMessage(LegacyText.colored(PREFIX + legacyText));
    }
}
