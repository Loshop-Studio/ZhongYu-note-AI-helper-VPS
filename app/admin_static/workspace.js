// Preserve previously issued administrator setup URLs. Student forms also work without JavaScript.
if ((location.hostname === '127.0.0.1' || location.hostname === 'localhost') && location.pathname === '/' && (/^#activate=/.test(location.hash) || /^#(overview|history|sessions|settings|files|accounts)$/.test(location.hash))) {
  location.replace('/admin' + location.hash);
}

// Keep native form navigation for older classroom browsers.
(function () {
  var form = document.forms[0];
  if (!form || !form.elements.username || !form.elements.password) return;
  var submit = form.getElementsByTagName('button')[0];
  var label = submit.innerHTML, timer;
  submit.setAttribute('aria-live', 'polite');
  form.onsubmit = function () {
    if (submit.disabled) return false;
    submit.disabled = true;
    submit.innerHTML = '正在验证账号并同步设置…';
    timer = window.setTimeout(function () {
      submit.innerHTML = '仍在等待响应，请检查网络连接…';
    }, 8000);
  };
  function reset() {
    window.clearTimeout(timer);
    submit.disabled = false;
    submit.innerHTML = label;
  }
  if (window.addEventListener) window.addEventListener('pageshow', reset, false);
  else if (window.attachEvent) window.attachEvent('onpageshow', reset);
}());
