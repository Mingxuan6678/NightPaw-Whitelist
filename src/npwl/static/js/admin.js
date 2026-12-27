/* ============================================================
   落叶飘零 · 管理后台脚本

   只做两件事，都是把 Flask-Admin 原来的内联事件换掉：
   1) 删除前确认（原本 onclick="safeConfirm(...)"）
   2) 批量操作（原本 onclick="modelActions.execute(...)"）

   为什么要换：本站 CSP 是 script-src 'self'、没有 unsafe-inline，
   内联事件会被浏览器直接拦掉。拦掉的后果不是"按钮没反应"，
   而是"确认框消失、表单照样提交" —— 也就是点一下垃圾桶就真的删了。
   CSP nonce 对内联事件属性也无效，只能改成 data-* + 事件委托。
   ============================================================ */
(function () {
    'use strict';

    function closestTrigger(target, attribute) {
        if (!target || !target.closest) { return null; }
        return target.closest('[' + attribute + ']');
    }

    document.addEventListener('click', function (event) {
        // 复制按钮（新建应用后那串一次性的 client_secret）
        var copyTrigger = closestTrigger(event.target, 'data-copy');
        if (copyTrigger) {
            event.preventDefault();
            var selector = copyTrigger.getAttribute('data-copy');
            var target = selector ? document.querySelector(selector) : null;
            if (!target) { return; }

            var text = (target.textContent || '').trim();
            var markDone = function () {
                var original = copyTrigger.textContent;
                copyTrigger.textContent = '已复制';
                setTimeout(function () { copyTrigger.textContent = original; }, 1600);
            };
            var fallback = function () {
                // 没有剪贴板权限（http、老浏览器）时退回"选中 + execCommand"
                var range = document.createRange();
                range.selectNodeContents(target);
                var selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                try {
                    if (document.execCommand('copy')) { markDone(); }
                } catch (error) { /* 复制失败就让用户手动选 */ }
                selection.removeAllRanges();
            };

            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text).then(markDone, fallback);
            } else {
                fallback();
            }
            return;
        }

        // 危险操作确认
        var confirmTrigger = closestTrigger(event.target, 'data-confirm');
        if (confirmTrigger) {
            var message = confirmTrigger.getAttribute('data-confirm') || '确定执行这个操作？';
            if (!window.confirm(message)) {
                event.preventDefault();
                event.stopPropagation();
            }
            return;
        }

        // 批量操作（Flask-Admin 的 actions.js 提供 modelActions）
        var actionTrigger = closestTrigger(event.target, 'data-model-action');
        if (actionTrigger) {
            event.preventDefault();
            var name = actionTrigger.getAttribute('data-model-action');
            if (window.modelActions && typeof window.modelActions.execute === 'function') {
                window.modelActions.execute(name);
            }
        }
    }, true);

    // ---------------- 侧栏折叠 / 手机抽屉 ----------------
    var app = document.getElementById('adm-app');
    var collapse = document.getElementById('adm-side-toggle');
    var mobileToggle = document.getElementById('adm-mobile-toggle');
    var backdrop = document.getElementById('adm-backdrop');
    var storageKey = 'npwl-admin-sidebar-collapsed';

    if (app && collapse) {
        try {
            if (window.innerWidth > 900 && window.localStorage.getItem(storageKey) === '1') {
                app.classList.add('is-collapsed');
            }
        } catch (error) { /* 隐私模式下 localStorage 不可用，忽略即可 */ }

        collapse.addEventListener('click', function () {
            if (window.innerWidth <= 900) {
                app.classList.remove('is-mobile-open');
                return;
            }
            var collapsed = app.classList.toggle('is-collapsed');
            collapse.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            collapse.setAttribute('aria-label', collapsed ? '展开侧栏' : '折叠侧栏');
            try { window.localStorage.setItem(storageKey, collapsed ? '1' : '0'); } catch (error) { }
        });
    }

    function setMobileOpen(open) {
        if (!app) { return; }
        app.classList.toggle('is-mobile-open', open);
        if (mobileToggle) {
            mobileToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        }
    }

    if (mobileToggle) {
        mobileToggle.addEventListener('click', function () {
            setMobileOpen(!app.classList.contains('is-mobile-open'));
        });
    }
    if (backdrop) {
        backdrop.addEventListener('click', function () { setMobileOpen(false); });
    }
    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') { setMobileOpen(false); }
    });

    // ---------------- .env 保存后的自动刷新 ----------------
    var reloadNotice = document.querySelector('[data-auto-reload]');
    if (reloadNotice) {
        var delay = parseInt(reloadNotice.getAttribute('data-auto-reload'), 10);
        if (!isNaN(delay) && delay >= 1000) {
            window.setTimeout(function () { window.location.reload(); }, delay);
        }
    }
}());
