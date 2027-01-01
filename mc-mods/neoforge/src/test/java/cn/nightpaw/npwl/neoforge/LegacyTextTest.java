package cn.nightpaw.npwl.neoforge;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class LegacyTextTest {

    @Test
    void stripsColorCodesAndKeepsAllTextAndNewlines() {
        assertEquals("你还没有开通白名单\n请到 https://example.com 绑定。",
                LegacyText.colored("&c&l你还没有开通白名单\n&r&7请到 &bhttps://example.com &7绑定。").getString());
    }

    @Test
    void leavesUnknownAmpersandSequencesAlone() {
        assertEquals("A & B &z C", LegacyText.colored("A & B &z C").getString());
        assertEquals("", LegacyText.colored(null).getString());
    }
}
