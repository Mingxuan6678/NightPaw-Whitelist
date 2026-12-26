/* ============================================================
   落叶飘零 · 公共脚本
   只做三件实用的事：
   1. 防止重复提交（点一下按钮后变灰，避免连点建两个账号）
   2. 发送邮箱验证码 + 60 秒倒计时
   3. 记录 Turnstile 是否已完成（发送验证码前检查一下，少一次白跑）
   ============================================================ */
(function () {
    'use strict';

    var turnstileToken = '';

    // Turnstile 验证完成时由 Cloudflare 的 api.js 回调
    window.turnstileCallback = function (token) {
        turnstileToken = token || '';
        if (!token) { return; }

        // 人机验证页（Microsoft 登录 / 绑定）：验证一通过就自动提交，少点一次
        var form = document.querySelector('form[data-auto-submit-on-turnstile]');
        if (form && !form.dataset.submitted) {
            form.dataset.submitted = '1';
            if (typeof form.requestSubmit === 'function') {
                form.requestSubmit();
            } else {
                form.submit();
            }
        }
    };

    function showMessage(el, text, kind) {
        if (!el) { return; }
        el.textContent = text;
        el.hidden = false;
        el.className = 'alert ' + (kind === 'error' ? 'alert-error' : 'alert-success');
    }

    /* ---------------- 1. 防重复提交 ---------------- */
    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!(form instanceof HTMLFormElement)) { return; }
        if (form.hasAttribute('data-allow-multi-submit')) { return; }

        var button = event.submitter || form.querySelector('[type="submit"]');
        if (!button || button.disabled) { return; }

        // 关键：不能在 submit 事件里"同步"禁用按钮。
        // 1) 按钮一旦 disabled，它的 name/value 就不会进入表单数据 ——
        //    授权页的两个按钮靠 name="decision" 区分同意/拒绝，同步禁用会把这个值丢掉；
        // 2) 部分浏览器（Firefox/Safari）还会因此直接取消这次提交。
        // 所以等这一帧的提交真正开始之后（setTimeout 0），再把按钮变灰。
        setTimeout(function () {
            button.disabled = true;
            button.setAttribute('aria-disabled', 'true');
            button.textContent = '处理中…';
        }, 0);
    });

    /* ---------------- 2. 发送验证码 ---------------- */
    function startCountdown(button, counter, seconds) {
        var remaining = seconds;
        button.disabled = true;
        button.textContent = '已发送';
        if (counter) {
            counter.hidden = false;
            counter.textContent = remaining + ' 秒后可重新发送';
        }

        var timer = setInterval(function () {
            remaining -= 1;
            if (counter) { counter.textContent = remaining + ' 秒后可重新发送'; }
            if (remaining <= 0) {
                clearInterval(timer);
                button.disabled = false;
                button.textContent = '发送验证码';
                if (counter) { counter.hidden = true; }
            }
        }, 1000);
    }

    document.querySelectorAll('[data-send-code]').forEach(function (button) {
        button.addEventListener('click', function () {
            var form = button.closest('form');
            var emailInput = document.getElementById(button.dataset.emailInput || 'email');
            var messageEl = form ? form.querySelector('[data-message]') : null;
            var counter = form ? form.querySelector('[data-counter]') : null;
            var email = emailInput ? emailInput.value.trim() : '';

            if (!email) {
                showMessage(messageEl, '请先填写邮箱地址', 'error');
                if (emailInput) { emailInput.focus(); }
                return;
            }
            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                showMessage(messageEl, '邮箱格式不正确', 'error');
                return;
            }

            // 页面有人机验证组件时，先确认已经通过（服务端还会再验一次）
            var widget = form ? form.querySelector('.cf-turnstile') : null;
            var tokenField = form ? form.querySelector('input[name="cf-turnstile-response"]') : null;
            var token = (tokenField && tokenField.value) || turnstileToken;
            if (widget && !token) {
                showMessage(messageEl, '请先完成上面的人机验证', 'error');
                return;
            }

            var csrfField = form ? form.querySelector('input[name="csrf_token"]') : null;
            var originalText = button.textContent;
            button.disabled = true;
            button.textContent = '发送中…';

            fetch(button.dataset.sendCode, {
                method: 'POST',
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                body: new URLSearchParams({
                    email: email,
                    csrf_token: csrfField ? csrfField.value : ''
                })
            }).then(function (response) {
                return response.json();
            }).then(function (data) {
                if (data && data.success) {
                    showMessage(messageEl, data.message || '验证码已发送', 'ok');
                    startCountdown(button, counter, 60);
                } else {
                    showMessage(messageEl, (data && data.message) || '发送失败，请稍后重试', 'error');
                    button.disabled = false;
                    button.textContent = originalText;
                }
            }).catch(function () {
                showMessage(messageEl, '网络错误，请稍后重试', 'error');
                button.disabled = false;
                button.textContent = originalText;
            });
        });
    });
    /* ---------------- 4. 危险操作确认（data-confirm） ----------------
       本站 CSP 是 script-src 'self'，内联 onclick 会被拦掉，
       所以危险操作（比如解绑 Microsoft）用 data-confirm + 事件委托。 */
    document.addEventListener('click', function (event) {
        var trigger = event.target && event.target.closest
            ? event.target.closest('[data-confirm]') : null;
        if (!trigger) { return; }
        var message = trigger.getAttribute('data-confirm') || '确定执行这个操作？';
        if (!window.confirm(message)) {
            event.preventDefault();
            event.stopPropagation();
        }
    }, true);
}());
