// Preserve previously issued administrator setup URLs. Student forms also work without JavaScript.
if ((location.hostname === '127.0.0.1' || location.hostname === 'localhost') && location.pathname === '/' && (/^#activate=/.test(location.hash) || /^#(overview|history|sessions|settings|files|accounts)$/.test(location.hash))) {
  location.replace('/admin' + location.hash);
}
