package cn.nightpaw.npwl.whitelist;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;
import java.util.logging.Level;
import java.util.stream.Stream;
import org.bukkit.command.PluginCommand;
import org.bukkit.plugin.java.JavaPlugin;
import org.bukkit.scheduler.BukkitTask;

/**
 * 插件入口：负责启动、定时同步、心跳，以及给监听器/命令提供当前配置。
 *
 * 线程模型：
 *   - 网络请求一律在异步线程（runTaskTimerAsynchronously / runTaskAsynchronously）；
 *   - 玩家登录事件本来就在异步线程里，所以那边可以直接发 HTTP；
 *   - 命令回复统一用 runTask 切回主线程再发，避免在异步线程碰玩家连接。
 *
 * 配置热重载：state 是一个不可变快照，重载时整体替换。已经跑着的异步任务拿的是
 * 旧快照，最多多跑一轮就结束，不会出现"读到一半配置"的中间状态。
 */
public final class WhitelistPlugin extends JavaPlugin {

    /** 一次配置快照（重载时整体替换，避免并发读到半新半旧的配置） */
    public static final class RunState {
        private final PluginConfig config;
        private final WhitelistCache cache;
        private final SiteClient client;
        private final Messages messages;
        private final boolean disabled;

        RunState(PluginConfig config, WhitelistCache cache, SiteClient client, Messages messages, boolean disabled) {
            this.config = config;
            this.cache = cache;
            this.client = client;
            this.messages = messages;
            this.disabled = disabled;
        }

        public PluginConfig config() {
            return config;
        }

        public WhitelistCache cache() {
            return cache;
        }

        /** 没配好时为 null */
        public SiteClient client() {
            return client;
        }

        public Messages messages() {
            return messages;
        }

        public boolean disabled() {
            return disabled;
        }
    }

    /** /fl status 要显示的那堆数字 */
    public static final class SyncStatus {
        public final long lastAttemptMillis;
        public final long lastSuccessMillis;
        public final String lastError;
        public final boolean syncing;
        public final int remoteCount;

        SyncStatus(long lastAttemptMillis, long lastSuccessMillis, String lastError, boolean syncing, int remoteCount) {
            this.lastAttemptMillis = lastAttemptMillis;
            this.lastSuccessMillis = lastSuccessMillis;
            this.lastError = lastError;
            this.syncing = syncing;
            this.remoteCount = remoteCount;
        }
    }

    private volatile RunState state;
    private volatile long lastAttemptMillis = 0L;
    private volatile long lastSuccessMillis = 0L;
    private volatile String lastError = null;
    private volatile String lastEtag = null;
    // 名单版本号（网站响应里的 # rev=…）。
    // 用它判断"名单变没变"比 ETag/304 更可靠：有些代理会把 If-None-Match 吃掉，
    // 那样每次都回 200，插件就会每分钟重写一次缓存、多打一条"同步成功"。
    private volatile String lastRev = null;
    private final AtomicBoolean syncing = new AtomicBoolean(false);
    private final AtomicBoolean retryScheduled = new AtomicBoolean(false);
    private final AtomicInteger joinCheckFailures = new AtomicInteger();
    private volatile long lastJoinFailureLoggedMillis = 0L;

    private BukkitTask syncTask;
    private BukkitTask retryTask;
    private BukkitTask heartbeatTask;

    // ------------------------------------------------------------------ 生命周期

    /**
     * 从旧插件名 FallenLeavesWhitelist 的数据目录平滑迁移。
     *
     * 只复制首次需要的东西（config.yml / 手动名单 / 上次名单），新目录已经有配置时不覆盖；
     * 旧目录保留给服主自己确认后删除。
     */
    private void migrateLegacyDataFolder() {
        Path current = getDataFolder().toPath();
        Path legacy = current.resolveSibling("FallenLeavesWhitelist");
        if (Files.exists(current.resolve("config.yml")) || !Files.isDirectory(legacy)) {
            return;
        }
        try {
            Files.createDirectories(current);
            int copied = 0;
            try (Stream<Path> files = Files.list(legacy)) {
                for (Path source : files.toList()) {
                    String name = source.getFileName().toString();
                    if (!Files.isRegularFile(source) || !(name.equals("config.yml")
                            || name.equals("manual-allow.txt") || name.equals("manual-deny.txt")
                            || name.equals("last-known-whitelist.txt"))) {
                        continue;
                    }
                    Path target = current.resolve(name);
                    if (!Files.exists(target)) {
                        Files.copy(source, target);
                        copied++;
                    }
                }
            }
            if (copied > 0) {
                getLogger().info("已从旧插件目录 FallenLeavesWhitelist 复制 " + copied
                        + " 个配置文件/名单到 NPWLWhitelist；旧目录保留，确认无误后可手动删除。");
            }
        } catch (IOException e) {
            getLogger().log(Level.WARNING,
                    "从旧插件目录迁移配置失败，请手动复制 config.yml 和 manual-*.txt 到 plugins/NPWLWhitelist", e);
        }
    }

    @Override
    public void onEnable() {
        // 插件改名后，首次启动先从 plugins/FallenLeavesWhitelist 复制旧配置/名单；
        // 之后 saveDefaultConfig 只在还没有 config.yml 时生成模板。
        migrateLegacyDataFolder();
        saveDefaultConfig();

        WhitelistCache cache = new WhitelistCache();
        try {
            cache.loadFromDirectory(getDataFolder().toPath());
        } catch (Exception e) {
            getLogger().log(Level.WARNING, "读取本地名单文件失败（会当成空名单继续跑）", e);
        }

        state = buildState(cache);

        for (String problem : state.config().problems()) {
            getLogger().warning("[配置] " + problem);
        }

        getServer().getPluginManager().registerEvents(new JoinGateListener(this), this);
        registerCommand();
        rescheduleSync();
        scheduleHeartbeat();
        logStartupSummary();
    }

    @Override
    public void onDisable() {
        cancel(syncTask);
        cancel(retryTask);
        cancel(heartbeatTask);
        RunState current = state;
        if (current != null) {
            try {
                current.cache().saveManual(getDataFolder().toPath());
            } catch (Exception e) {
                getLogger().log(Level.WARNING, "退出时保存手动名单失败", e);
            }
        }
        getLogger().info("NPWL白名单插件已卸载（玩家现在进服不受白名单限制，注意！）");
    }

    private static void cancel(BukkitTask task) {
        if (task != null) {
            task.cancel();
        }
    }

    private RunState buildState(WhitelistCache cache) {
        PluginConfig config = PluginConfig.load(getConfig());
        SiteClient client = null;
        boolean disabled = false;

        if (config.siteUrl.isEmpty() || config.apiKey.isEmpty() || config.apiKey.length() < 16) {
            disabled = true;
        } else if (config.siteUrl.startsWith("http://") && !config.allowInsecureHttp) {
            disabled = true;
        } else {
            client = new SiteClient(config.siteUrl, config.apiKey, config.timeoutSeconds);
        }

        return new RunState(config, cache, client, new Messages(config), disabled);
    }

    private void registerCommand() {
        PluginCommand command = getCommand("fl");
        if (command == null) {
            getLogger().warning("plugin.yml 里没有注册 fl 命令，/fl 将不可用");
            return;
        }
        AdminCommand handler = new AdminCommand(this);
        command.setExecutor(handler);
        command.setTabCompleter(handler);
    }

    // ------------------------------------------------------------------ 对外给监听器/命令用

    public RunState state() {
        return state;
    }

    public WhitelistCache cache() {
        return state.cache();
    }

    public SyncStatus syncStatus() {
        return new SyncStatus(lastAttemptMillis, lastSuccessMillis, lastError,
                syncing.get(), state.cache().remoteCount());
    }

    public String lastSyncError() {
        return lastError;
    }

    /** 当前名单版本号（网站算的哈希），/fl status 里会显示，方便核对两边是不是同一份名单 */
    public String lastRev() {
        return lastRev;
    }

    /** 登录时即时查询失败：限流打日志，别让一次全服重启刷出几千行 */
    public void noteJoinCheckFailure(Exception e) {
        joinCheckFailures.incrementAndGet();
        long now = System.currentTimeMillis();
        if (now - lastJoinFailureLoggedMillis > 60_000L) {
            lastJoinFailureLoggedMillis = now;
            getLogger().warning("登录时实时查询账号站失败（累计 " + joinCheckFailures.get()
                    + " 次，只每 60 秒记一条）：" + e.getMessage());
        }
    }

    public void saveManualLists() {
        try {
            cache().saveManual(getDataFolder().toPath());
        } catch (Exception e) {
            getLogger().log(Level.WARNING, "保存手动名单失败", e);
        }
    }

    /** /fl reload：重读 config.yml，重建客户端，重新排任务 */
    public void reloadAll() {
        reloadConfig();
        lastEtag = null;
        cancel(retryTask);
        retryScheduled.set(false);
        state = buildState(state.cache());
        for (String problem : state.config().problems()) {
            getLogger().warning("[配置] " + problem);
        }
        rescheduleSync();
        scheduleHeartbeat();
        logStartupSummary();
    }

    // ------------------------------------------------------------------ 同步

    private void rescheduleSync() {
        cancel(syncTask);
        syncTask = null;
        RunState current = state;
        if (current.disabled()) {
            return;
        }
        long period = Math.max(1, current.config().syncIntervalSeconds) * 20L;
        long delay = current.config().syncOnStartup ? 20L : period;
        syncTask = getServer().getScheduler().runTaskTimerAsynchronously(
                this, () -> syncAsync(false, null), delay, period);
    }

    /**
     * 拉一次名单。
     *
     * @param force    true 表示要完整内容（忽略 ETag），/fl sync 用
     * @param callback 结束后回调（自动切回主线程），可为 null
     */
    public void syncAsync(boolean force, Consumer<SyncStatus> callback) {
        RunState current = state;
        if (current.disabled() || current.client() == null) {
            notifyLater(callback);
            return;
        }
        if (!syncing.compareAndSet(false, true)) {
            // 已经有一次在跑了，不排队，直接回当前状态
            notifyLater(callback);
            return;
        }

        lastAttemptMillis = System.currentTimeMillis();
        final String etag = force ? null : lastEtag;

        getServer().getScheduler().runTaskAsynchronously(this, () -> {
            try {
                SiteClient.FetchResult result = current.client().fetchWhitelist(etag);
                // 判断"名单到底变没变"：优先看 rev（可靠），304 只是顺带的支持。
                // 有代理会吃掉 If-None-Match，那样永远回 200，只靠 304 就会每分钟空转一次。
                boolean unchanged = result.notModified
                        || (result.rev != null && result.rev.equals(lastRev));
                // 上一次失败的话，这次成功要单独打一行，否则"宕机恢复了"在日志里看不出来
                boolean recovered = lastError != null;

                if (unchanged) {
                    lastSuccessMillis = System.currentTimeMillis();
                    lastError = null;
                    if (result.rev != null) {
                        lastRev = result.rev;
                    }
                    if (recovered) {
                        getLogger().info("与账号站的连接已恢复（名单未变，rev=" + lastRev + "）");
                    } else {
                        getLogger().fine("名单未变（rev=" + lastRev + "），跳过写盘");
                    }
                } else {
                    current.cache().replaceRemote(result.names);
                    lastEtag = result.etag;
                    if (result.rev != null) {
                        lastRev = result.rev;
                    }
                    lastSuccessMillis = System.currentTimeMillis();
                    lastError = null;
                    if (current.config().keepLastKnownList) {
                        try {
                            current.cache().saveLastKnown(getDataFolder().toPath());
                        } catch (Exception e) {
                            getLogger().warning("把名单存到本地失败（重启后可能丢缓存）：" + e.getMessage());
                        }
                    }
                    getLogger().info("白名单同步成功，当前 " + current.cache().remoteCount()
                            + " 人（rev=" + lastRev + "）");
                }
            } catch (Exception e) {
                lastError = describeError(e);
                getLogger().warning("白名单同步失败：" + lastError);
                scheduleRetry();
            } finally {
                syncing.set(false);
            }
            notifyLater(callback);
        });
    }

    private void notifyLater(Consumer<SyncStatus> callback) {
        if (callback == null) {
            return;
        }
        SyncStatus snapshot = syncStatus();
        // 命令发送者多数是玩家连接，切回主线程再发消息最稳
        getServer().getScheduler().runTask(this, () -> callback.accept(snapshot));
    }

    private void scheduleRetry() {
        RunState current = state;
        if (current.disabled()) {
            return;
        }
        if (!retryScheduled.compareAndSet(false, true)) {
            return;
        }
        long ticks = Math.max(1, current.config().retrySeconds) * 20L;
        retryTask = getServer().getScheduler().runTaskLaterAsynchronously(this, () -> {
            retryScheduled.set(false);
            getLogger().info("重试同步白名单…");
            syncAsync(false, null);
        }, ticks);
    }

    private static String describeError(Exception e) {
        if (e instanceof SiteClient.SiteHttpException) {
            return e.getMessage();
        }
        if (e instanceof java.net.http.HttpTimeoutException) {
            return "请求账号站超时（网络慢或网站卡住了）";
        }
        if (e instanceof java.net.ConnectException) {
            return "连不上账号站（检查 site.url、网站是否在跑、以及服务器出网是否正常）";
        }
        if (e instanceof javax.net.ssl.SSLException) {
            return "和账号站建立 HTTPS 失败（证书问题？）";
        }
        String message = e.getMessage();
        return message == null ? e.getClass().getSimpleName() : message;
    }

    // ------------------------------------------------------------------ 心跳

    private void scheduleHeartbeat() {
        cancel(heartbeatTask);
        heartbeatTask = null;
        RunState current = state;
        if (current.disabled()) {
            return;
        }
        // 30 秒后发第一次，之后每 5 分钟一次
        heartbeatTask = getServer().getScheduler().runTaskTimerAsynchronously(this, () -> {
            RunState now = state;
            if (now.disabled() || now.client() == null) {
                return;
            }
            try {
                // 用 getDescription() 而不是 Paper 的 getPluginMeta()：前者 Spigot 也有
                now.client().heartbeat(serverName(), getDescription().getVersion(), onlinePlayerCount());
            } catch (Exception e) {
                getLogger().fine("心跳上报失败（不影响放行）：" + e.getMessage());
            }
        }, 600L, 6000L);
    }

    private String serverName() {
        String configured = getConfig().getString("site.server-name", "");
        if (configured != null && !configured.trim().isEmpty()) {
            return configured.trim();
        }
        return getServer().getName();
    }

    private int onlinePlayerCount() {
        try {
            return getServer().getOnlinePlayers().size();
        } catch (Exception e) {
            return 0;
        }
    }

    // ------------------------------------------------------------------ 启动摘要

    private void logStartupSummary() {
        RunState current = state;
        getLogger().info("========== NPWL白名单插件 ==========");
        getLogger().info("账号站      : " + current.config().siteUrl);
        if (current.disabled()) {
            getLogger().severe("插件未启用：config.yml 的 site.api-key / site.url 没配好，所有人都会被挡在门外。");
            getLogger().severe("配好后执行 /fl reload，不用重启服务端。");
            return;
        }
        Path folder = getDataFolder().toPath();
        getLogger().info("本地名单    : " + current.cache().remoteCount() + " 人"
                + "（手动放行 " + current.cache().manualAllowCount()
                + " / 手动封禁 " + current.cache().manualDenyCount() + "）");
        getLogger().info("同步间隔    : " + current.config().syncIntervalSeconds + " 秒"
                + "，登录即时查询：" + (current.config().checkOnJoin ? "开" : "关")
                + "，保留上次名单：" + (current.config().keepLastKnownList ? "是" : "否"));
        getLogger().info("数据目录    : " + folder);
        getLogger().info("玩家进服时如果被拦，看这里有没有对应日志；临时放人用 /fl allow <名字>");
    }
}
