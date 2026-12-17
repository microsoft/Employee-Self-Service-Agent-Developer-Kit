import { expect, test, type Page } from '@playwright/test';
import { sessionSchema, type BrowserSession } from '../../shared/contracts';
import { cardFixture } from '../card-fixtures';
import { alpha, beta } from '../agent-fixtures';

function composer(page: Page) {
  return page.getByRole('textbox', { name: 'Message input box', exact: true });
}
function transcript(page: Page) {
  return page.locator('.webchat__basic-transcript');
}
function nextSession(page: Page) {
  return page.waitForResponse(response => new URL(response.url()).pathname === '/api/session' &&
    response.request().method() === 'POST').then(async response => sessionSchema.parse(await response.json()));
}

async function prepareSignIn(page: Page, account = 'all') {
  // Keep sign-in offline without intercepting the page's unload requests.
  await page.evaluate(() => {
    const open = window.open;
    window.open = () => { window.open = open; return null; };
  });
  await page.getByRole('button', { name: 'Sign in to WorkIQ', exact: true }).click();
  const link = page.getByRole('link', { name: 'Continue to Microsoft sign-in' });
  await expect(link).toHaveAttribute('href', /^https:\/\/login\.microsoftonline\.com\//);
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(page.getByText('Window blocked or closed? Use the sign-in link above.', { exact: true })).toBeVisible();
  const authorization = new URL((await link.getAttribute('href'))!);
  const callback = new URL(authorization.searchParams.get('redirect_uri')!);
  expect(callback.hostname).toBe('localhost');
  callback.searchParams.set('state', authorization.searchParams.get('state')!);
  callback.searchParams.set('code', `fixture-${account}`);
  return callback;
}

async function deliverCallback(page: Page, callback: URL, expectedStatus = 200) {
  // Only the fixture's loopback callback is visited; MSAL's token exchange is offline.
  const popup = await page.context().newPage();
  try {
    const response = await popup.goto(callback.href);
    expect(response?.status(), await popup.locator('body').innerText()).toBe(expectedStatus);
    await expect(popup.getByText('Close this sign-in window and return to the original WorkIQ chat tab.', { exact: false })).toBeVisible();
    await expect(popup.getByRole('link')).toHaveCount(0);
  } finally {
    await popup.close();
  }
}

async function signIn(page: Page, account = 'all') {
  await deliverCallback(page, await prepareSignIn(page, account));
  await expect(page.getByRole('button', { name: 'Refresh agents', exact: true })).toBeEnabled();
}

async function send(page: Page, question: string, turn = 1) {
  await expect(composer(page)).toBeEnabled();
  await composer(page).fill(question);
  await composer(page).press('Enter');
  await expect(transcript(page)).toContainText(`First update ${turn}`);
  await expect(page.locator('.turn-status')).toHaveText('Responding...');
  await expect(page.locator('.response-progress')).toBeVisible();
  await expect(composer(page)).toBeDisabled();
  const id = await page.locator('.conversation-reference code').textContent();
  if (!id) throw new Error('No native conversation reference after progressive output');
  return id;
}

async function beginStream(page: Page) {
  await page.goto('/');
  await signIn(page);
  await page.getByRole('combobox', { name: 'Agent', exact: true }).selectOption(alpha.agentId);
  return send(page, 'Incremental browser question');
}

test('requires explicit sign-in and keeps tabs independent across reload and sign-out', async ({ page, context }) => {
  const opened = nextSession(page);
  const peer = await context.newPage();
  await Promise.all([page.goto('/'), peer.goto('/')]);
  const original = await opened;
  await expect(page.getByRole('heading', { name: 'Sign in to WorkIQ', exact: true })).toBeVisible();
  await expect(composer(page)).toBeDisabled();
  await expect(page.getByRole('combobox')).toBeDisabled();
  const firstCallback = await prepareSignIn(page, 'alpha');
  const peerCallback = await prepareSignIn(peer, 'beta');
  expect(firstCallback.searchParams.get('state')).not.toBe(peerCallback.searchParams.get('state'));
  await deliverCallback(peer, peerCallback);
  await expect(peer.getByRole('option', { name: /Delivery guide/ })).toHaveCount(1);
  await expect(peer.getByRole('option', { name: /Research partner/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  await deliverCallback(page, firstCallback);
  await expect(page.getByRole('option', { name: /Research partner/ })).toHaveCount(1);
  await expect(page.getByRole('option', { name: /Delivery guide/ })).toHaveCount(0);
  await page.getByRole('combobox').selectOption(alpha.agentId);
  await peer.getByRole('combobox').selectOption(beta.agentId);
  const [id, peerId] = await Promise.all([send(page, 'Before reload'), send(peer, 'Independent peer')]);

  const reopening = nextSession(page);
  await page.reload();
  const fresh = await reopening;
  expect(fresh.clientToken).not.toBe(original.clientToken);
  expect(fresh.userId).not.toBe(original.userId);
  await expect(page.getByRole('button', { name: 'Sign in to WorkIQ', exact: true })).toBeEnabled();
  await expect(page.getByRole('combobox')).toHaveValue('');
  await expect(composer(page)).toBeDisabled();
  await expect(transcript(page)).not.toContainText('Before reload');
  await expect(transcript(page)).not.toContainText('update 1');
  await expect.poll(async () => (await page.request.get('/api/auth/status', {
    headers: { 'X-Local-Client': original.clientToken }
  })).status()).toBe(401);
  await expect.poll(async () => (await (await page.request.get(`/__test/streams/${id}`)).json()).cancelled).toBe(true);
  expect((await peer.request.post(`/__test/streams/${peerId}/update`)).status()).toBe(204);
  await expect(transcript(peer)).toContainText('Second update 1');

  await signIn(page, 'alpha');
  await page.getByRole('button', { name: 'Sign out of this tab', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Sign in to WorkIQ', exact: true })).toBeEnabled();
  expect((await page.request.get('/api/auth/status', { headers: { 'X-Local-Client': fresh.clientToken } })).status()).toBe(401);
  expect((await peer.request.post(`/__test/streams/${peerId}/finish`)).status()).toBe(204);
  await expect(composer(peer)).toBeEnabled();
  await expect(peer.getByRole('combobox')).toHaveValue(beta.agentId);
  expect(await (await peer.request.get(`/__test/streams/${peerId}`)).json()).toMatchObject({ turns: 1, cancelled: false });
  expect(await (await page.request.get(`/__test/streams/${id}`)).json()).toMatchObject({ turns: 1, cancelled: true });
});

test('selects the full opaque agent ID and streams correlated replies and follow-ups in one native conversation', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await signIn(page);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('WorkIQ Agent Chat');
  await expect(page.getByRole('combobox', { name: 'Agent', exact: true })).toHaveValue('');
  await expect(page.locator('.chat-next-step')).toHaveText('Choose an agent to start a chat.');
  await expect(composer(page)).toBeDisabled();
  await page.getByRole('combobox').selectOption(beta.agentId);
  await expect(page.getByRole('heading', { level: 2, name: beta.name, exact: true })).toBeVisible();
  await expect(page.locator('.chat-next-step')).toHaveCount(0);
  await expect(page.locator('.turn-status')).toBeEmpty();
  const identity = page.locator('.agent-details');
  const details = page.locator('.conversation-details');
  for (const disclosure of [identity, details]) {
    await expect(disclosure).not.toHaveAttribute('open', '');
    await disclosure.locator('summary').focus();
    await page.keyboard.press('Enter');
    await expect(disclosure).toHaveAttribute('open', '');
    await page.keyboard.press('Enter');
    await expect(disclosure).not.toHaveAttribute('open', '');
  }
  await expect(identity.locator('code')).toHaveText(beta.agentId);
  const id = await send(page, 'Selected agent question');
  expect(await (await page.request.get(`/__test/streams/${id}`)).json()).toMatchObject({ agentId: beta.agentId, turns: 1 });
  expect((await page.request.post(`/__test/streams/${id}/update`)).status()).toBe(204);
  await expect(transcript(page)).toContainText('Second update 1');
  await expect(transcript(page)).not.toContainText('First update 1');
  expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(204);
  await expect(transcript(page).getByText('answer 1', { exact: true })).toBeVisible();
  await expect(transcript(page).getByText('Selected agent question', { exact: true })).toHaveCount(1);
  await expect(transcript(page).getByRole('link', { name: 'source', exact: true })).toHaveAttribute('href', 'https://example.com/source');
  await expect(page.locator('.turn-status')).toBeEmpty();
  await expect(page.locator('.response-progress')).toHaveCount(0);
  expect(await send(page, 'Follow-up question', 2)).toBe(id);
  expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(204);
  await expect(transcript(page).getByText('answer 2', { exact: true })).toBeVisible();
  await expect(transcript(page).getByText('answer 1', { exact: true })).toHaveCount(1);
  await expect(transcript(page).getByText('Follow-up question', { exact: true })).toHaveCount(1);
  expect(await (await page.request.get(`/__test/streams/${id}`)).json()).toMatchObject({ active: false, turns: 2 });
  expect(errors).toEqual([]);
});

for (const reset of ['New chat', 'agent switch']) {
  test(`cancels and isolates an active response on ${reset}`, async ({ page }) => {
    const id = await beginStream(page);
    if (reset === 'New chat') await page.getByRole('button', { name: 'New chat', exact: true }).click();
    else await page.getByRole('combobox').selectOption(beta.agentId);
    await expect(composer(page)).toBeEnabled();
    await expect(page.locator('.response-progress')).toHaveCount(0);
    await expect(page.locator('.turn-status')).toBeEmpty();
    await expect(transcript(page)).not.toContainText('update 1');
    await expect(transcript(page)).not.toContainText('Incremental browser question');
    await expect.poll(async () => (await (await page.request.get(`/__test/streams/${id}`)).json()).cancelled).toBe(true);
    expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(409);
    await expect(page.locator('.conversation-reference')).toHaveCount(0);
  });
}

test('marks a failed partial turn incomplete, hides unfinished cards and exposes safe diagnostics without replay', async ({ page }) => {
  const id = await beginStream(page);
  expect((await page.request.post(`/__test/streams/${id}/cards`, {
    data: { text: 'Unfinished response', cards: [cardFixture()] }
  })).status()).toBe(204);
  expect((await page.request.post(`/__test/streams/${id}/result-error`)).status()).toBe(204);
  await expect(transcript(page)).toContainText('Response incomplete. WorkIQ did not finish this turn.');
  await expect(page.getByRole('alert')).toContainText('WorkIQ reported a failed turn.');
  await expect(composer(page)).toBeDisabled();
  await expect(page.locator('.adaptive-card')).toHaveCount(0);
  await expect(page.locator('.response-progress')).toHaveCount(0);
  const details = page.locator('.error-diagnostics');
  await expect(details).not.toHaveAttribute('open', '');
  await details.locator('summary').focus();
  await page.keyboard.press('Enter');
  await expect(details.getByText('200', { exact: true })).toBeVisible();
  await expect(details).toContainText('HTTP success is not a completed answer');
  await expect(details).toContainText('66666666-6666-4666-8666-666666666666');
  await expect(details.getByText('InvalidRequest', { exact: true })).toBeVisible();
  await expect(details.getByText('Throttled', { exact: true })).toBeVisible();
  await expect(page.locator('body')).not.toContainText('fixture-private');
  await expect(page.locator('body')).not.toContainText('fixture-secret');
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect(composer(page)).toBeEnabled();
  await expect(transcript(page)).not.toContainText('Response incomplete');
  expect(await (await page.request.get(`/__test/streams/${id}`)).json()).toMatchObject({ active: false, turns: 1 });
});

test('keeps mobile feedback accessible and renders only safe final cards and local actions', async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce', forcedColors: 'active' });
  const requests: string[] = [];
  page.on('request', request => { if (request.url().startsWith('https://example.com/')) requests.push(request.url()); });
  await context.route('https://example.com/**', route => route.fulfill({ contentType: 'text/html', body: 'Offline link target' }));
  const id = await beginStream(page);
  await composer(page).scrollIntoViewIfNeeded();
  await expect(page.locator('.response-progress')).toBeInViewport();
  await expect(page.locator('.turn-status')).toHaveAttribute('aria-live', 'polite');
  await expect(page.locator('.turn-status')).toHaveAttribute('aria-atomic', 'true');
  await expect(page.locator('.response-progress > span')).toHaveCSS('animation-name', 'none');
  await expect(page.locator('.response-progress > span')).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  const unsafe = {
    type: 'AdaptiveCard', version: '1.5', backgroundImage: 'https://example.com/background',
    body: [
      { type: 'TextBlock', text: '<script>window.cardScriptRan = true</script> [Bad link](javascript:alert(1))', wrap: true },
      { type: 'Input.Text', id: 'request', label: 'Request detail' },
      { type: 'Image', url: 'https://example.com/image' },
      { type: 'Media', poster: 'https://example.com/poster', sources: [{ mimeType: 'video/mp4', url: 'https://example.com/video' }] }
    ],
    actions: [
      { type: 'Action.Submit', title: 'Submit request', data: { command: 'test-only' } },
      { type: 'Action.Execute', title: 'Execute request', verb: 'test-only' },
      { type: 'Action.OpenUrl', title: 'Unsafe action', url: 'javascript:alert(1)' }
    ]
  };
  expect((await page.request.post(`/__test/streams/${id}/cards`, {
    data: { text: null, cards: [cardFixture(), unsafe] }
  })).status()).toBe(204);
  await expect(page.locator('.adaptive-card')).toHaveCount(0);
  expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(204);
  const cards = page.locator('.adaptive-card');
  await expect(cards).toHaveCount(2);
  await expect(transcript(page)).not.toContainText('First update 1');
  await expect(transcript(page).getByText('Example request summary', { exact: true })).toHaveCount(1);
  await expect(cards.getByRole('button', { name: 'Submit request', exact: true })).toBeDisabled();
  await expect(cards.getByRole('button', { name: 'Execute request', exact: true })).toBeDisabled();
  await expect(cards.getByRole('link', { name: 'Unsafe action', exact: true })).toBeDisabled();
  await expect(cards.getByRole('textbox', { name: 'Request detail', exact: true })).toBeDisabled();
  await expect(cards.locator('a[href^="javascript:"], script, iframe, video, audio, img[src^="https:"]')).toHaveCount(0);
  await expect(cards.locator('[style*="https://"]')).toHaveCount(0);
  expect(await page.evaluate(() => 'cardScriptRan' in window)).toBe(false);
  expect(requests).toEqual([]);
  await cards.getByRole('button', { name: 'Details', exact: true }).press('Enter');
  await expect(cards.getByText('More details for this request.', { exact: true })).toBeVisible();
  await cards.getByRole('button', { name: 'Local preview', exact: true }).click();
  await expect(cards.getByText('Preview contents.', { exact: true })).toBeVisible();
  const opening = page.waitForEvent('popup');
  await cards.getByRole('link', { name: 'Open support guide', exact: true }).click();
  const popup = await opening;
  await expect(popup).toHaveURL('https://example.com/guide');
  expect(await popup.evaluate(() => window.opener === null)).toBe(true);
  await popup.close();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(cards.locator('.ac-actionSet').first()).toHaveCSS('flex-direction', 'column');
  await expect(composer(page)).toBeEnabled();
  expect(await send(page, 'Follow-up after cards', 2)).toBe(id);
  expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(204);
  await expect(transcript(page).getByText('answer 2', { exact: true })).toBeVisible();
  await expect(cards).toHaveCount(2);
});

test('releases a session that opens after page disposal and reloads a restored page signed out', async ({ page }) => {
  let deliver!: () => void;
  const gate = new Promise<void>(resolve => { deliver = resolve; });
  let report!: (session: BrowserSession) => void;
  const opened = new Promise<BrowserSession>(resolve => { report = resolve; });
  const requests: string[] = [];
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  await page.route('**/api/session', async route => {
    const response = await route.fetch();
    report(sessionSchema.parse(await response.json()));
    await gate;
    await route.fulfill({ response });
  }, { times: 1 });
  await page.goto('/');
  const abandoned = await opened;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
  const released = page.waitForResponse(response => response.request().method() === 'DELETE');
  deliver();
  expect((await released).status()).toBe(204);
  await page.waitForLoadState('networkidle');
  expect(requests).not.toContain('/api/connect');
  expect((await page.request.get('/api/auth/status', { headers: { 'X-Local-Client': abandoned.clientToken } })).status()).toBe(401);
  const reopening = nextSession(page);
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
  expect((await reopening).clientToken).not.toBe(abandoned.clientToken);
  await expect(page.getByRole('button', { name: 'Sign in to WorkIQ', exact: true })).toBeEnabled();
  await expect(composer(page)).toBeDisabled();
});

test('does not open a replacement session when page exit races with sign-out', async ({ page }) => {
  const requests: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/session') requests.push(request.method());
  });
  await page.goto('/');
  await signIn(page);
  let deliver!: () => void;
  const gate = new Promise<void>(resolve => { deliver = resolve; });
  let report!: () => void;
  const deleted = new Promise<void>(resolve => { report = resolve; });
  await page.route('**/api/session', async route => {
    const response = await route.fetch();
    report();
    await gate;
    await route.fulfill({ response });
  }, { times: 1 });
  await page.getByRole('button', { name: 'Sign out of this tab', exact: true }).click();
  await deleted;
  await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent('pagehide'));
    window.dispatchEvent(new PageTransitionEvent('pagehide'));
  });
  const released = page.waitForResponse(response => response.request().method() === 'DELETE');
  deliver();
  expect((await released).status()).toBe(204);
  await page.waitForLoadState('networkidle');
  expect(requests).toEqual(['POST', 'DELETE']);
});

test('recovers from a sign-in exchange failure and keeps an empty catalog disabled', async ({ page }) => {
  await page.goto('/');
  await deliverCallback(page, await prepareSignIn(page, 'exchange-error'), 400);
  await expect(page.getByRole('alert')).toContainText('could not exchange the authorization code');
  await expect(page.getByRole('alert')).toContainText('AADSTS7000218');
  await expect(page.locator('body')).not.toContainText('fixture-private-diagnostic');
  await expect(composer(page)).toBeDisabled();
  await signIn(page, 'empty');
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByText('No WorkIQ agents are available for this account.', { exact: true })).toBeVisible();
  await expect(page.getByRole('combobox')).toBeDisabled();
  await expect(composer(page)).toBeDisabled();
});

test('releases nested card carousel resources on New chat', async ({ page }) => {
  const id = await beginStream(page);
  const carousel = {
    type: 'AdaptiveCard', version: '1.6', body: [{
      type: 'Carousel', timer: 5000, loop: false, pages: ['First slide', 'Second slide'].map(text => ({
        type: 'CarouselPage', items: [{ type: 'TextBlock', text, wrap: true }]
      }))
    }]
  };
  expect((await page.request.post(`/__test/streams/${id}/cards`, {
    data: { cards: [{ ...carousel, actions: [{ type: 'Action.ShowCard', title: 'Nested carousel', card: carousel }] }] }
  })).status()).toBe(204);
  expect((await page.request.post(`/__test/streams/${id}/finish`)).status()).toBe(204);
  await page.getByRole('button', { name: 'Nested carousel', exact: true }).click();
  await expect(page.locator('.adaptive-card .swiper-initialized')).toHaveCount(2);
  for (const element of await page.locator('.adaptive-card .swiper-initialized').all()) {
    await element.evaluate(node => {
      if (!('swiper' in node) || typeof node.swiper !== 'object' || !node.swiper ||
          !('on' in node.swiper) || typeof node.swiper.on !== 'function') throw new Error('Missing SDK carousel');
      if ('autoplay' in node.swiper && typeof node.swiper.autoplay === 'object' &&
          node.swiper.autoplay && 'running' in node.swiper.autoplay && node.swiper.autoplay.running) {
        throw new Error('Card carousel must not autoplay');
      }
      node.swiper.on('destroy', () => {
        document.body.dataset.carouselDisposed = String(Number(document.body.dataset.carouselDisposed ?? 0) + 1);
      });
    });
  }
  await page.getByRole('button', { name: 'Nested carousel', exact: true }).click();
  await expect(page.locator('.adaptive-card .swiper-initialized')).toHaveCount(1);
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect(page.locator('body')).toHaveAttribute('data-carousel-disposed', '2');
  await expect(page.locator('.adaptive-card')).toHaveCount(0);
});
