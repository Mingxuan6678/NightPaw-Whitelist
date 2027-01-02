package cn.nightpaw.npwl.neoforge;

import cn.nightpaw.npwl.whitelist.SiteClient;
import cn.nightpaw.npwl.whitelist.WhitelistCache;
import java.nio.file.Path;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.dedicated.DedicatedServer;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.ModContainer;
import net.neoforged.fml.common.Mod;
import net.neoforged.fml.config.ConfigTracker;
import net.neoforged.fml.config.ModConfig;
import net.neoforged.fml.loading.FMLPaths;
import net.neoforged.neoforge.common.NeoForge;
import net.neoforged.neoforge.event.RegisterCommandsEvent;
import net.neoforged.neoforge.event.server.ServerStartingEvent;
import net.neoforged.neoforge.event.server.ServerStoppingEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * NPWL 白名单 NeoForge Mod。
 *
 * 网络请求与定时任务都在独立的守护线程里执行，不占用 Minecraft 主线程；
 * 玩家认证完成的瞬间由登录 Mixin 调用 {@link #checkLogin(String)} 决定是否放行。
 * 名单缓存和 HTTP 客户端直接复用 Bukkit 插件的纯 Java 实现。
 */
@Mod(NpwlNeoForge.MOD_ID)
public final class NpwlNeoForge {

    public static final String MOD_ID = "npwlwhitelist";
    public static final String VERSION = "0.0.2-beta.1";
    private static final Logger LOGGER = LoggerFactory.getLogger("NPWLWhitelistNeoForge");
    private static volatile NpwlNeoForge instance;

    /** 一次配置快照；reload 时整体替换，后台任务不会读到半新半旧的配置。 */
    public static final class RunState {
        private final NeoForgeConfig config;
        private final WhitelistCache cache;
        private final SiteClient client;
        private final ModMessages messages;
        private final boolean disabled;

        RunState(NeoForgeConfig config, WhitelistCache cache, SiteClient client, ModMessages messages, boolean disabled) {
            this.config = config;
            this.cache = cache;
            this.client = client;
            this.messages = messages;
            this.disabled = disabled;
        }

        public NeoForgeConfig config() {
            return config;
        }

        public WhitelistCache cache() {
            return cache;
        }

        public SiteClient client() {
            return client;
        }

        public ModMessages messages() {
            return messages;
        }

        public boolean disabled() {
            return disabled;
        }
    }

    /** /fl status 要显示的运行数字。 */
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
    private volatile MinecraftServer server;
    private volatile ScheduledExecutorService scheduler;
    private volatile ScheduledFuture<?> syncTask;
    private volatile ScheduledFuture<?> retryTask;
    private volatile ScheduledFuture<?> heartbeatTask;

    private volatile long lastAttemptMillis = 0L;
    private volatile long lastSuccessMillis = 0L;
    private volatile String lastError = null;
    private volatile String lastEtag = null;
    private volatile String lastRev = null;
    private final AtomicBoolean syncing = new AtomicBoolean(false);
    private final AtomicBoolean retryScheduled = new AtomicBoolean(false);
    private final AtomicInteger joinCheckFailures = new AtomicInteger();
    private volatile long lastJoinFailureLoggedMillis = 0L;

    public NpwlNeoForge(IEventBus modEventBus, ModContainer modContainer) {
        instance = this;
        modContainer.registerConfig(ModConfig.Type.COMMON, NeoForgeConfig.SPEC);

        NeoForge.EVENT_BUS.addListener(this::onServerStarting);
        NeoForge.EVENT_BUS.addListener(this::onServerStopping);
        NeoForge.EVENT_BUS.addListener(this::onRegisterCommands);
    }

    public static NpwlNeoForge instance() {
        return instance;
    }

    // ------------------------------------------------------------------ 生命周期

    private synchronized void onServerStarting(ServerStartingEvent event) {
        stopRuntime(false);
        this.server = event.getServer();
        WhitelistCache cache = new WhitelistCache();
        try {
            cache.loadFromDirectory(dataDirectory());
        } catch (Exception e) {
            LOGGER.warn("读取本地名单文件失败（会当成空名单继续跑）", e);
        }
        lastAttemptMillis = 0L;
        lastSuccessMillis = 0L;
        lastError = null;
        lastEtag = null;
        lastRev = null;
        syncing.set(false);
        retryScheduled.set(false);
        joinCheckFailures.set(0);
        lastJoinFailureLoggedMillis = 0L;

        state = buildState(cache);
        scheduler = Executors.newSingleThreadScheduledExecutor(runnable -> {
            Thread thread = new Thread(runnable, "NPWL-Whitelist-NeoForge");
            thread.setDaemon(true);
            return thread;
        });
        logProblems();
        logStartupSummary();
        rescheduleSync();
        scheduleHeartbeat();
    }

    private synchronized void onServerStopping(ServerStoppingEvent event) {
        stopRuntime(true);
    }

    private synchronized void stopRuntime(boolean logStopped) {
        cancel(syncTask);
        cancel(retryTask);
        cancel(heartbeatTask);
        syncTask = null;
        retryTask = null;
        heartbeatTask = null;
        retryScheduled.set(false);

        ScheduledExecutorService executor = scheduler;
        scheduler = null;
        if (executor != null) {
            executor.shutdownNow();
        }
        RunState current = state;
        if (current != null) {
            try {
                current.cache().saveManual(dataDirectory());
            } catch (Exception e) {
                LOGGER.warn("退出时保存手动名单失败", e);
            }
        }
        if (logStopped) {
            LOGGER.info("NPWL白名单 Mod 已停止（服务端停止后不再校验；重新开服会恢复）");
        }
    }

    public Path dataDirectory() {
        return FMLPaths.CONFIGDIR.get().resolve(MOD_ID);
    }

    private RunState buildState(WhitelistCache cache) {
        NeoForgeConfig config = NeoForgeConfig.load();
        SiteClient client = null;
        boolean disabled = false;
        if (config.siteUrl.isEmpty() || config.apiKey.isEmpty() || config.apiKey.length() < 16) {
            disabled = true;
        } else if (config.siteUrl.startsWith("http://") && !config.allowInsecureHttp) {
            disabled = true;
        } else {
            client = new SiteClient(config.siteUrl, config.apiKey, config.timeoutSeconds);
        }
        return new RunState(config, cache, client, new ModMessages(config), disabled);
    }

    public void onRegisterCommands(RegisterCommandsEvent event) {
        AdminCommands.register(event.getDispatcher(), this);
    }

    // ------------------------------------------------------------------ 登录闸门

    /**
     * 登录验证（由登录 Mixin 在玩家进入世界前调用）。
     *
     * @return null 表示放行；否则返回要发给客户端的断开原因
     */
    public Component checkLogin(String playerName) {
        RunState current = state;
        if (current == null) {
            return null;
        }
        if (current.disabled()) {
            if (current.config().allowWhenEmpty) {
                return null;
            }
            return LegacyText.colored("&c服务器白名单还没配置好，请联系服主");
        }

        WhitelistCache.Decision decision = current.cache().decide(playerName);
        if (decision.allowed) {
            return null;
        }
        if (decision.source == WhitelistCache.Source.MANUAL_DENY) {
            LOGGER.info("拦截玩家 {}：被管理员手动移出白名单", playerName);
            return current.messages().deniedManual(playerName);
        }

        if (current.config().checkOnJoin && current.client() != null) {
            try {
                SiteClient.CheckResult result = current.client().check(playerName);
                if (result.allowed) {
                    current.cache().addRemote(result.canonicalName == null ? playerName : result.canonicalName);
                    LOGGER.info("即时放行玩家 {}（网站确认已绑定）", playerName);
                    return null;
                }
                LOGGER.info("拦截玩家 {}：网站确认未绑定（{}）", playerName, result.reason);
                return current.messages().denied(playerName, result.reason);
            } catch (Exception e) {
                noteJoinCheckFailure(e);
            }
        }

        if (!current.cache().hasRemote() && current.config().allowWhenEmpty) {
            LOGGER.warn("放行玩家 {}：本地名单为空，且 allow-when-empty=true", playerName);
            return null;
        }

        LOGGER.info("拦截玩家 {}：本地名单里没有，且网站暂时连不上", playerName);
        return current.messages().deniedSiteDown(playerName, lastError);
    }

    /** 登录时即时查询失败：限流打日志，避免全服重启时刷出几千行。 */
    public void noteJoinCheckFailure(Exception e) {
        joinCheckFailures.incrementAndGet();
        long now = System.currentTimeMillis();
        if (now - lastJoinFailureLoggedMillis > 60_000L) {
            lastJoinFailureLoggedMillis = now;
            LOGGER.warn("登录时实时查询账号站失败（累计 {} 次，只每 60 秒记一条）：{}",
                    joinCheckFailures.get(), e.getMessage());
        }
    }

    // ------------------------------------------------------------------ 对外给命令使用

    public MinecraftServer server() {
        return server;
    }

    public RunState state() {
        return state;
    }

    public SyncStatus syncStatus() {
        RunState current = state;
        return new SyncStatus(lastAttemptMillis, lastSuccessMillis, lastError,
                syncing.get(), current == null ? 0 : current.cache().remoteCount());
    }

    public String lastSyncError() {
        return lastError;
    }

    public String lastRev() {
        return lastRev;
    }

    public void saveManualLists() {
        RunState current = state;
        if (current == null) {
            return;
        }
        try {
            current.cache().saveManual(dataDirectory());
        } catch (Exception e) {
            LOGGER.warn("保存手动名单失败", e);
        }
    }

    /** /fl reload：重新读取 TOML、重建客户端并重排同步与心跳任务。 */
    public synchronized void reloadAll() {
        if (state == null) {
            return;
        }
        // ConfigTracker 不接受对已加载配置重复调用 loadConfigs（会输出含完整配置内容的警告），
        // 所以先卸载 COMMON 配置再按磁盘内容重新加载。
        ConfigTracker.INSTANCE.unloadConfigs(ModConfig.Type.COMMON);
        ConfigTracker.INSTANCE.loadConfigs(ModConfig.Type.COMMON, FMLPaths.CONFIGDIR.get());
        lastEtag = null;
        cancel(retryTask);
        retryTask = null;
        retryScheduled.set(false);
        state = buildState(state.cache());
        logProblems();
        rescheduleSync();
        scheduleHeartbeat();
        logStartupSummary();
    }

    // ------------------------------------------------------------------ 同步

    private synchronized void rescheduleSync() {
        cancel(syncTask);
        syncTask = null;
        RunState current = state;
        ScheduledExecutorService executor = scheduler;
        if (current == null || current.disabled() || executor == null) {
            return;
        }
        long periodMillis = Math.max(1, current.config().syncIntervalSeconds) * 1000L;
        long initialMillis = current.config().syncOnStartup ? 0L : periodMillis;
        syncTask = executor.scheduleWithFixedDelay(() -> syncAsync(false, null),
                initialMillis, periodMillis, TimeUnit.MILLISECONDS);
    }

    /**
     * 拉一次名单。同步请求不会排队：已经在拉时直接回调当前状态。
     */
    public void syncAsync(boolean force, Consumer<SyncStatus> callback) {
        RunState current = state;
        ScheduledExecutorService executor = scheduler;
        if (current == null || current.disabled() || current.client() == null || executor == null) {
            notifyLater(callback);
            return;
        }
        if (!syncing.compareAndSet(false, true)) {
            notifyLater(callback);
            return;
        }

        lastAttemptMillis = System.currentTimeMillis();
        final String etag = force ? null : lastEtag;
        try {
            executor.execute(() -> {
                try {
                    SiteClient.FetchResult result = current.client().fetchWhitelist(etag);
                    boolean unchanged = result.notModified
                            || (result.rev != null && result.rev.equals(lastRev));
                    boolean recovered = lastError != null;
                    if (unchanged) {
                        lastSuccessMillis = System.currentTimeMillis();
                        lastError = null;
                        if (result.rev != null) {
                            lastRev = result.rev;
                        }
                        if (recovered) {
                            LOGGER.info("与账号站的连接已恢复（名单未变，rev={}）", lastRev);
                        } else {
                            LOGGER.debug("名单未变（rev={}），跳过写盘", lastRev);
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
                                current.cache().saveLastKnown(dataDirectory());
                            } catch (Exception e) {
                                LOGGER.warn("把名单存到本地失败（重启后可能丢缓存）：{}", e.getMessage());
                            }
                        }
                        LOGGER.info("白名单同步成功，当前 {} 人（rev={}）", current.cache().remoteCount(), lastRev);
                    }
                } catch (Exception e) {
                    lastError = describeError(e);
                    LOGGER.warn("白名单同步失败：{}", lastError);
                    scheduleRetry();
                } finally {
                    syncing.set(false);
                }
                notifyLater(callback);
            });
        } catch (java.util.concurrent.RejectedExecutionException e) {
            syncing.set(false);
        }
    }

    private void notifyLater(Consumer<SyncStatus> callback) {
        if (callback == null) {
            return;
        }
        SyncStatus snapshot = syncStatus();
        MinecraftServer currentServer = server;
        if (currentServer != null) {
            currentServer.execute(() -> callback.accept(snapshot));
        }
    }

    private void scheduleRetry() {
        RunState current = state;
        ScheduledExecutorService executor = scheduler;
        if (current == null || current.disabled() || executor == null || executor.isShutdown()) {
            return;
        }
        if (!retryScheduled.compareAndSet(false, true)) {
            return;
        }
        long delayMillis = Math.max(1, current.config().retrySeconds) * 1000L;
        try {
            retryTask = executor.schedule(() -> {
                retryScheduled.set(false);
                LOGGER.info("重试同步白名单…");
                syncAsync(false, null);
            }, delayMillis, TimeUnit.MILLISECONDS);
        } catch (java.util.concurrent.RejectedExecutionException e) {
            retryScheduled.set(false);
        }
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

    private synchronized void scheduleHeartbeat() {
        cancel(heartbeatTask);
        heartbeatTask = null;
        RunState current = state;
        ScheduledExecutorService executor = scheduler;
        if (current == null || current.disabled() || executor == null) {
            return;
        }
        // 30 秒后发第一次，之后每 5 分钟一次
        heartbeatTask = executor.scheduleWithFixedDelay(() -> {
            RunState now = state;
            if (now == null || now.disabled() || now.client() == null) {
                return;
            }
            try {
                now.client().heartbeat(serverName(), VERSION, onlinePlayerCount());
            } catch (Exception e) {
                LOGGER.debug("心跳上报失败（不影响放行）：{}", e.getMessage());
            }
        }, 30_000L, 300_000L, TimeUnit.MILLISECONDS);
    }

    private String serverName() {
        RunState current = state;
        if (current != null && !current.config().serverName.isEmpty()) {
            return current.config().serverName;
        }
        MinecraftServer currentServer = server;
        if (currentServer == null) {
            return "NeoForge Server";
        }
        if (currentServer instanceof DedicatedServer dedicated) {
            return dedicated.getServerName();
        }
        return currentServer.getServerModName();
    }

    private int onlinePlayerCount() {
        MinecraftServer currentServer = server;
        if (currentServer == null) {
            return 0;
        }
        try {
            return currentServer.getPlayerCount();
        } catch (Exception e) {
            return 0;
        }
    }

    // ------------------------------------------------------------------ 启动摘要

    private void logProblems() {
        RunState current = state;
        if (current == null) {
            return;
        }
        for (String problem : current.config().problems()) {
            LOGGER.warn("[配置] {}", problem);
        }
    }

    private void logStartupSummary() {
        RunState current = state;
        if (current == null) {
            return;
        }
        LOGGER.info("========== NPWL白名单 Mod（NeoForge） ==========");
        LOGGER.info("账号站      : {}", current.config().siteUrl);
        LOGGER.info("配置文件    : {}", FMLPaths.CONFIGDIR.get().resolve(MOD_ID + "-common.toml"));
        LOGGER.info("数据目录    : {}", dataDirectory());
        if (current.disabled()) {
            LOGGER.error("Mod 未启用：site.api-key / site.url 没配好，所有人都会被挡在门外。配好后执行 /fl reload，不用重启服务端。");
            return;
        }
        LOGGER.info("本地名单    : {} 人（手动放行 {} / 手动封禁 {}）",
                current.cache().remoteCount(), current.cache().manualAllowCount(), current.cache().manualDenyCount());
        LOGGER.info("同步间隔    : {} 秒，登录即时查询：{}，保留上次名单：{}",
                current.config().syncIntervalSeconds,
                current.config().checkOnJoin ? "开" : "关",
                current.config().keepLastKnownList ? "是" : "否");
        LOGGER.info("玩家进服时如果被拦，看这里有没有对应日志；临时放人用 /fl allow <名字>");
    }

    private static void cancel(ScheduledFuture<?> task) {
        if (task != null) {
            task.cancel(false);
        }
    }
}
