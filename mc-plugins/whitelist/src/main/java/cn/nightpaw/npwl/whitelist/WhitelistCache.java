package cn.nightpaw.npwl.whitelist;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 本地白名单缓存。
 *
 * 放行规则（从上到下，先命中先返回）：
 *   1. 被管理员 /fl deny 挡掉的人 → 拦（哪怕网站上绑定了）
 *   2. 被管理员 /fl allow 手动放行的人 → 放（网站挂了也能进）
 *   3. 网站名单里的人 → 放
 *   4. 都不是 → 交给调用方（去网站问一次，或者按配置决定）
 *
 * MC 用户名大小写不敏感（Notch 和 notch 是同一个人），所以内部一律用小写做键，
 * 但对外显示时用网站给的规范写法，免得玩家看到自己的名字被改了大小写。
 *
 * 这一层同样不碰 Bukkit，方便单元测试。
 */
public final class WhitelistCache {

    /** 这个玩家是靠什么规则被放行/拦下的 */
    public enum Source {
        MANUAL_DENY,
        MANUAL_ALLOW,
        REMOTE,
        UNKNOWN
    }

    public static final class Decision {
        public final boolean allowed;
        public final Source source;

        Decision(boolean allowed, Source source) {
            this.allowed = allowed;
            this.source = source;
        }

        public static Decision allow(Source source) {
            return new Decision(true, source);
        }

        public static Decision deny(Source source) {
            return new Decision(false, source);
        }
    }

    /** 文件名：手动放行 / 手动封禁 / 上次成功拉到的网站名单 */
    public static final String FILE_MANUAL_ALLOW = "manual-allow.txt";
    public static final String FILE_MANUAL_DENY = "manual-deny.txt";
    public static final String FILE_LAST_KNOWN = "last-known-whitelist.txt";

    private final Set<String> remote = ConcurrentHashMap.newKeySet();
    private final Map<String, String> remoteCanonical = new ConcurrentHashMap<>();
    private final Set<String> manualAllow = ConcurrentHashMap.newKeySet();
    private final Map<String, String> manualAllowCanonical = new ConcurrentHashMap<>();
    private final Set<String> manualDeny = ConcurrentHashMap.newKeySet();
    private final Map<String, String> manualDenyCanonical = new ConcurrentHashMap<>();

    /** MC 用户名合法字符：字母、数字、下划线，1-16 位 */
    public static boolean isValidName(String name) {
        if (name == null) {
            return false;
        }
        String trimmed = name.trim();
        if (trimmed.isEmpty() || trimmed.length() > 16) {
            return false;
        }
        for (int i = 0; i < trimmed.length(); i++) {
            char c = trimmed.charAt(i);
            boolean ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
            if (!ok) {
                return false;
            }
        }
        return true;
    }

    private static String key(String name) {
        return name.trim().toLowerCase(Locale.ROOT);
    }

    // ------------------------------------------------------------------ 判定

    public Decision decide(String playerName) {
        if (playerName == null || playerName.isBlank()) {
            return Decision.deny(Source.UNKNOWN);
        }
        String k = key(playerName);
        if (manualDeny.contains(k)) {
            return Decision.deny(Source.MANUAL_DENY);
        }
        if (manualAllow.contains(k)) {
            return Decision.allow(Source.MANUAL_ALLOW);
        }
        if (remote.contains(k)) {
            return Decision.allow(Source.REMOTE);
        }
        return Decision.deny(Source.UNKNOWN);
    }

    // ------------------------------------------------------------------ 网站名单

    /** 用网站返回的整张名单替换本地缓存（304 没变化时不用调） */
    public void replaceRemote(Collection<String> names) {
        Set<String> newKeys = ConcurrentHashMap.newKeySet();
        Map<String, String> newCanonical = new ConcurrentHashMap<>();
        if (names != null) {
            for (String raw : names) {
                if (raw == null) {
                    continue;
                }
                String name = raw.trim();
                if (!isValidName(name)) {
                    continue;
                }
                String k = key(name);
                newKeys.add(k);
                newCanonical.put(k, name);
            }
        }
        remote.clear();
        remote.addAll(newKeys);
        remoteCanonical.clear();
        remoteCanonical.putAll(newCanonical);
    }

    /** 单个补进缓存（玩家当场被网站确认放行时用，省得等下一轮同步） */
    public void addRemote(String name) {
        if (!isValidName(name)) {
            return;
        }
        String k = key(name);
        remote.add(k);
        remoteCanonical.put(k, name.trim());
    }

    public int remoteCount() {
        return remote.size();
    }

    public boolean hasRemote() {
        return !remote.isEmpty();
    }

    /** 网站名单（按字母序，规范大小写） */
    public List<String> remoteNames() {
        List<String> list = new ArrayList<>(remoteCanonical.values());
        Collections.sort(list, String.CASE_INSENSITIVE_ORDER);
        return list;
    }

    public String canonicalName(String playerName) {
        if (playerName == null) {
            return null;
        }
        String k = key(playerName);
        String canonical = remoteCanonical.get(k);
        if (canonical == null) {
            canonical = manualAllowCanonical.get(k);
        }
        return canonical == null ? playerName.trim() : canonical;
    }

    // ------------------------------------------------------------------ 手动名单

    /** @return true 表示确实改了（之前不在名单里） */
    public boolean addManualAllow(String name) {
        if (!isValidName(name)) {
            return false;
        }
        String k = key(name);
        manualDeny.remove(k);
        manualDenyCanonical.remove(k);
        boolean added = manualAllow.add(k);
        manualAllowCanonical.put(k, name.trim());
        return added;
    }

    public boolean removeManualAllow(String name) {
        if (name == null) {
            return false;
        }
        String k = key(name);
        manualAllowCanonical.remove(k);
        return manualAllow.remove(k);
    }

    /** @return true 表示确实改了 */
    public boolean addManualDeny(String name) {
        if (!isValidName(name)) {
            return false;
        }
        String k = key(name);
        manualAllow.remove(k);
        manualAllowCanonical.remove(k);
        boolean added = manualDeny.add(k);
        manualDenyCanonical.put(k, name.trim());
        return added;
    }

    public boolean removeManualDeny(String name) {
        if (name == null) {
            return false;
        }
        String k = key(name);
        manualDenyCanonical.remove(k);
        return manualDeny.remove(k);
    }

    public int manualAllowCount() {
        return manualAllow.size();
    }

    public int manualDenyCount() {
        return manualDeny.size();
    }

    public List<String> manualAllowNames() {
        List<String> list = new ArrayList<>(manualAllowCanonical.values());
        Collections.sort(list, String.CASE_INSENSITIVE_ORDER);
        return list;
    }

    public List<String> manualDenyNames() {
        List<String> list = new ArrayList<>(manualDenyCanonical.values());
        Collections.sort(list, String.CASE_INSENSITIVE_ORDER);
        return list;
    }

    // ------------------------------------------------------------------ 落盘

    /** 启动时把手动名单和上次的网站名单读回来（文件不存在不算错） */
    public void loadFromDirectory(Path dir) {
        readNameFile(dir.resolve(FILE_MANUAL_ALLOW), manualAllow, manualAllowCanonical);
        readNameFile(dir.resolve(FILE_MANUAL_DENY), manualDeny, manualDenyCanonical);
        readNameFile(dir.resolve(FILE_LAST_KNOWN), remote, remoteCanonical);
    }

    /** 手动名单有变动就存一次（很频繁也不怕，文件就几十行） */
    public void saveManual(Path dir) {
        writeNameFile(dir.resolve(FILE_MANUAL_ALLOW), manualAllowCanonical);
        writeNameFile(dir.resolve(FILE_MANUAL_DENY), manualDenyCanonical);
    }

    /**
     * 把这次成功拉到的网站名单存下来，重启后如果网站正好挂了也能用。
     * 注意：只有 keep-last-known-list=true 时才该调用。
     */
    public void saveLastKnown(Path dir) {
        writeNameFile(dir.resolve(FILE_LAST_KNOWN), remoteCanonical);
    }

    public void clearLastKnownFile(Path dir) {
        try {
            Files.deleteIfExists(dir.resolve(FILE_LAST_KNOWN));
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static void readNameFile(Path file, Set<String> keys, Map<String, String> canonical) {
        if (!Files.isRegularFile(file)) {
            return;
        }
        try {
            for (String raw : Files.readAllLines(file, StandardCharsets.UTF_8)) {
                String name = raw.trim();
                if (name.isEmpty() || name.startsWith("#")) {
                    continue;
                }
                // 文件是手写的，格式不对就跳过，别让一个错别字把插件弄崩
                String pure = name;
                int hash = pure.indexOf('#');
                if (hash > 0) {
                    pure = pure.substring(0, hash).trim();
                }
                if (!isValidName(pure)) {
                    continue;
                }
                String k = key(pure);
                keys.add(k);
                canonical.put(k, pure);
            }
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static void writeNameFile(Path file, Map<String, String> canonical) {
        List<String> names = new ArrayList<>(canonical.values());
        Collections.sort(names, String.CASE_INSENSITIVE_ORDER);
        StringBuilder sb = new StringBuilder();
        sb.append("# 这个文件由插件自动维护，手改也可以，一行一个 MC ID\n");
        for (String name : names) {
            sb.append(name).append('\n');
        }
        try {
            Path parent = file.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            // 先写临时文件再改名：避免正好在写的时候被外力打断，留下半个文件
            Path tmp = file.resolveSibling(file.getFileName() + ".tmp");
            Files.writeString(tmp, sb.toString(), StandardCharsets.UTF_8);
            try {
                Files.move(tmp, file, java.nio.file.StandardCopyOption.REPLACE_EXISTING,
                        java.nio.file.StandardCopyOption.ATOMIC_MOVE);
            } catch (IOException atomicUnsupported) {
                Files.move(tmp, file, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
