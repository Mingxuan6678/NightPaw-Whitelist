package cn.nightpaw.npwl.neoforge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import cn.nightpaw.npwl.whitelist.WhitelistCache;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class WhitelistCacheTest {

    @Test
    void denyOverridesAllowAndRemoteNamesAreCaseInsensitive() {
        WhitelistCache cache = new WhitelistCache();
        cache.replaceRemote(List.of("Alice"));
        assertTrue(cache.decide("alice").allowed);
        assertEquals("Alice", cache.canonicalName("ALICE"));

        cache.addManualDeny("aLiCe");
        WhitelistCache.Decision denied = cache.decide("Alice");
        assertFalse(denied.allowed);
        assertEquals(WhitelistCache.Source.MANUAL_DENY, denied.source);

        cache.addManualAllow("ALICE");
        WhitelistCache.Decision allowed = cache.decide("alice");
        assertTrue(allowed.allowed);
        assertEquals(WhitelistCache.Source.MANUAL_ALLOW, allowed.source);
        assertEquals(1, cache.manualAllowCount());
        assertEquals(0, cache.manualDenyCount());
    }

    @Test
    void manualListsAndLastKnownNamesSurviveRestart(@TempDir Path dir) throws Exception {
        WhitelistCache first = new WhitelistCache();
        first.replaceRemote(List.of("Alice", "Charlie"));
        first.addManualAllow("Bob");
        first.addManualDeny("Eve");
        first.saveManual(dir);
        first.saveLastKnown(dir);
        assertEquals(List.of("last-known-whitelist.txt", "manual-allow.txt", "manual-deny.txt"),
                Files.list(dir).map(p -> p.getFileName().toString()).sorted().toList());

        WhitelistCache second = new WhitelistCache();
        second.loadFromDirectory(dir);
        assertTrue(second.decide("alice").allowed);
        assertEquals(WhitelistCache.Source.REMOTE, second.decide("alice").source);
        assertEquals(WhitelistCache.Source.MANUAL_ALLOW, second.decide("bob").source);
        assertEquals(WhitelistCache.Source.MANUAL_DENY, second.decide("eve").source);
        assertFalse(second.decide("mallory").allowed);
        assertEquals(2, second.remoteCount());
    }

    @Test
    void invalidMinecraftNamesAreRejected() {
        WhitelistCache cache = new WhitelistCache();
        assertFalse(WhitelistCache.isValidName(""));
        assertFalse(WhitelistCache.isValidName("name with space"));
        assertFalse(WhitelistCache.isValidName("this_name_is_too_long"));
        assertTrue(WhitelistCache.isValidName("Valid_Name_16"));
        assertFalse(cache.addManualAllow("bad-name"));
        assertEquals(0, cache.manualAllowCount());
    }
}
