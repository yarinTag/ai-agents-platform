async function openContext(browser, appOrigin, apiOrigin, token) {
  const context = await browser.newContext();
  await context.addInitScript(({ appOrigin, token }) => {
    if (location.origin !== appOrigin) return;
    localStorage.setItem('agents_platform_auth_token', token);
    localStorage.setItem('i18n_locale', 'en');
  }, { appOrigin, token });
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === appOrigin) return route.continue();
    if (url.origin === 'http://localhost:8000' && url.pathname.startsWith('/api/v1/')) {
      return route.continue({ url: apiOrigin + url.pathname + url.search });
    }
    return route.abort();
  });
  return context;
}

module.exports = { openContext };
