package cn.nightpaw.npwl.neoforge;

import net.minecraft.ChatFormatting;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.MutableComponent;
import net.minecraft.network.chat.Style;

/** 把配置里的 & 颜色代码转成 NeoForge 的 Component。 */
public final class LegacyText {
    private LegacyText() {
    }

    public static Component colored(String legacyText) {
        if (legacyText == null || legacyText.isEmpty()) {
            return Component.empty();
        }
        MutableComponent result = Component.empty();
        StringBuilder buffer = new StringBuilder();
        Style style = Style.EMPTY;
        for (int i = 0; i < legacyText.length(); i++) {
            char c = legacyText.charAt(i);
            if ((c == '&' || c == '\u00a7') && i + 1 < legacyText.length()) {
                ChatFormatting format = ChatFormatting.getByCode(Character.toLowerCase(legacyText.charAt(i + 1)));
                if (format != null) {
                    if (buffer.length() > 0) {
                        result.append(Component.literal(buffer.toString()).withStyle(style));
                        buffer.setLength(0);
                    }
                    style = apply(style, format);
                    i++;
                    continue;
                }
            }
            buffer.append(c);
        }
        if (buffer.length() > 0) {
            result.append(Component.literal(buffer.toString()).withStyle(style));
        }
        return result;
    }

    private static Style apply(Style style, ChatFormatting format) {
        if (format == ChatFormatting.RESET) {
            return Style.EMPTY;
        }
        if (format.isColor()) {
            return style.withColor(format);
        }
        if (format == ChatFormatting.BOLD) {
            return style.withBold(true);
        }
        if (format == ChatFormatting.ITALIC) {
            return style.withItalic(true);
        }
        if (format == ChatFormatting.UNDERLINE) {
            return style.withUnderlined(true);
        }
        if (format == ChatFormatting.STRIKETHROUGH) {
            return style.withStrikethrough(true);
        }
        if (format == ChatFormatting.OBFUSCATED) {
            return style.withObfuscated(true);
        }
        return style;
    }
}
