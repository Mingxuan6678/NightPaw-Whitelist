/* OOBE：选择 MCSManager 时自动展开连接参数，选回插件时收起。 */
(function () {
    'use strict';
    var details = document.querySelector('.mcs-details');
    if (!details) { return; }
    var modes = document.querySelectorAll('input[name="whitelist_mode"]');
    for (var i = 0; i < modes.length; i += 1) {
        modes[i].addEventListener('change', function (event) {
            if (event.target.value === 'mcsm') {
                details.open = true;
            } else if (event.target.value === 'plugin') {
                details.open = false;
            }
        });
    }
}());
