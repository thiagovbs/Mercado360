const { test, expect } = require('@playwright/test');

test('base buttons, duplicate prevention and offline recovery', async ({ page, context, browserName }) => {
  await page.goto('http://localhost:8360');
  await page.getByRole('button', { name: 'Criar conta' }).click();
  await page.locator('#auth-name').fill('CI');
  await page.locator('#auth-email').fill('ci-' + browserName + '-' + Date.now() + '@example.com');
  await page.locator('#auth-password').fill('test-password-123');
  await page.locator('form button[type=submit]').click();
  await expect(page.locator('#status-text')).toHaveText('Em dia');
  await page.locator('#tab-base').click();
  await page.getByRole('button', { name: 'Importar texto' }).click();
  await page.locator('#base-name').fill('Arroz\nFeijão\nLeite\nArroz');
  await page.getByRole('button', { name: 'Importar', exact: true }).click();
  await expect(page.locator('.base-rows li')).toHaveCount(3);
  const buttons = page.getByRole('button', { name: /Adicionar à lista atual/ });
  await expect(buttons).toHaveCount(2);
  await expect(buttons.first()).toBeDisabled();
  await expect(buttons.last()).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Arroz', exact: true }).check();
  await expect(buttons.first()).toHaveText('Adicionar à lista atual (1)');
  await expect(buttons.last()).toHaveText('Adicionar à lista atual (1)');
  await buttons.first().click();
  await expect(page.locator('.items')).toContainText('Arroz');
  await page.locator('#tab-base').click();
  await expect(page.getByRole('checkbox', { name: /Arroz/ })).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Feijão', exact: true }).check();
  await buttons.last().click();
  await expect(page.locator('.items')).toContainText('Feijão');
  await expect(page.locator('#status-text')).toHaveText('Em dia');
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller) {
      await new Promise(resolve => navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true }));
    }
  });
  await context.setOffline(true);
  await page.locator('#tab-base').click();
  await page.getByRole('checkbox', { name: 'Leite', exact: true }).check();
  await buttons.last().click();
  await expect(page.locator('.items')).toContainText('Leite');
  await expect.poll(() => page.evaluate(() => window.M360Store.pendingCount())).toBeGreaterThan(0);
  await page.reload();
  await expect(page.locator('.items')).toContainText('Leite');
  await context.setOffline(false);
  await expect(page.locator('#status-text')).toHaveText('Em dia', { timeout: 30000 });
  await expect.poll(() => page.evaluate(() => window.M360Store.pendingCount())).toBe(0);
});
