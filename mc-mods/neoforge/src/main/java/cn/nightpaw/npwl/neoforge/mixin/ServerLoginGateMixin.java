package cn.nightpaw.npwl.neoforge.mixin;

import cn.nightpaw.npwl.neoforge.NpwlNeoForge;
import com.mojang.authlib.GameProfile;
import net.minecraft.network.chat.Component;
import net.minecraft.server.network.ServerLoginPacketListenerImpl;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * 在玩家认证完成、正式进入世界之前进行白名单校验。
 *
 * 这里对应服务端原版的 canPlayerLogin 检查位置：被拒绝的玩家只会在连接界面
 * 看到我们的提示，不会先加载玩家数据、进入世界再被踢下线。
 */
@Mixin(ServerLoginPacketListenerImpl.class)
public abstract class ServerLoginGateMixin {

    @Shadow
    public abstract void disconnect(Component reason);

    @Inject(method = "verifyLoginAndFinishConnectionSetup", at = @At("HEAD"), cancellable = true)
    private void npwl$checkWhitelist(GameProfile profile, CallbackInfo callback) {
        NpwlNeoForge mod = NpwlNeoForge.instance();
        if (mod == null) {
            return;
        }
        Component denial = mod.checkLogin(profile.getName());
        if (denial != null) {
            this.disconnect(denial);
            callback.cancel();
        }
    }
}
