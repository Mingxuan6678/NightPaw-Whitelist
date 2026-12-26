package cn.nightpaw.npwl.whitelist;

import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.AsyncPlayerPreLoginEvent;

/**
 * 玩家登录时的那道闸。
 *
 * 用 AsyncPlayerPreLoginEvent 而不是 PlayerLoginEvent，因为它比原版白名单检查还早：
 * 被拦的人连世界都进不去，客户端只会看到我们给的那段中文提示，不会有"进服两秒又被踢"的体验。
 */
public final class JoinGateListener implements Listener {

    private final WhitelistPlugin plugin;

    public JoinGateListener(WhitelistPlugin plugin) {
        this.plugin = plugin;
    }

    @EventHandler(priority = EventPriority.LOWEST)
    public void onAsyncPreLogin(AsyncPlayerPreLoginEvent event) {
        WhitelistPlugin.RunState state = plugin.state();
        if (state.disabled()) {
            // 插件自己没配好（比如没填 api-key），此时要么早就该拦，要么按配置放行，
            // 这里放行是为了不给玩家"服坏了"的错觉——真正的错误已经在控制台刷过了。
            if (state.config().allowWhenEmpty) {
                return;
            }
            event.disallow(AsyncPlayerPreLoginEvent.Result.KICK_WHITELIST,
                    Messages.colored("&c服务器白名单还没配置好，请联系服主"));
            return;
        }

        String name = event.getName();
        WhitelistCache.Decision decision = state.cache().decide(name);
        if (decision.allowed) {
            return;
        }

        // 被管理员明确挡掉的人，不用再去问网站
        if (decision.source == WhitelistCache.Source.MANUAL_DENY) {
            plugin.getLogger().info("拦截玩家 " + name + "：被管理员手动移出白名单");
            event.disallow(AsyncPlayerPreLoginEvent.Result.KICK_WHITELIST,
                    state.messages().deniedManual(name));
            return;
        }

        // 本地不知道这个人：当场去网站问一次（刚在网站绑完就想进服的场景）
        if (state.config().checkOnJoin && state.client() != null) {
            try {
                SiteClient.CheckResult result = state.client().check(name);
                if (result.allowed) {
                    // 网站说可以，顺手补进本地缓存，省得下一个同名的还要再问一次
                    state.cache().addRemote(result.canonicalName == null ? name : result.canonicalName);
                    plugin.getLogger().info("即时放行玩家 " + name + "（网站确认已绑定）");
                    return;
                }
                plugin.getLogger().info("拦截玩家 " + name + "：网站确认未绑定（" + result.reason + "）");
                event.disallow(AsyncPlayerPreLoginEvent.Result.KICK_WHITELIST,
                        state.messages().denied(name, result.reason));
                return;
            } catch (Exception e) {
                plugin.noteJoinCheckFailure(e);
                // 掉到下面按"连不上"处理
            }
        }

        // 连不上网站：如果本地名单是空的（比如服务端刚启动就断网），按 allow-when-empty 决定
        if (!state.cache().hasRemote() && state.config().allowWhenEmpty) {
            plugin.getLogger().warning("放行玩家 " + name + "：本地名单为空，且 allow-when-empty=true");
            return;
        }

        plugin.getLogger().info("拦截玩家 " + name + "：本地名单里没有，且网站暂时连不上");
        event.disallow(AsyncPlayerPreLoginEvent.Result.KICK_WHITELIST,
                state.messages().deniedSiteDown(name, plugin.lastSyncError()));
    }
}
