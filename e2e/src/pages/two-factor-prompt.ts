import type { Page } from '@playwright/test';

const registered = new WeakSet<Page>();

// A server with the two-factor authentication module (zl-ci) covers the home page with a "Please enable two-factor authentication" dialog for a user who has
// not set it up, and its overlay intercepts clicks. Registers, once per page, a handler that closes the dialog whenever it appears (it shows some time after
// the page has loaded, so a one-off check after goto misses it). A server without the module never shows the dialog, so the handler costs nothing there.
export const closeTwoFactorPrompt = async (page: Page): Promise<void> => {
  if (registered.has(page)) {
    return;
  }
  registered.add(page);
  await page.addLocatorHandler(page.getByRole('button', { name: 'Not now' }), async (notNow) => {
    await notNow.click();
  });
};
