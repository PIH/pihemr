import type { APIRequestContext, BrowserContext, Locator, Page } from '@playwright/test';
import { cleanupUser, createUserWithRole, newLoggedInContext } from '../fixtures/commands';
import { expect, test } from '../fixtures/test';
import { APPS, AppDashboardPage } from '../pages/app-dashboard-page';
import { getLocationName } from '../rest';
import type { TestUser, UserRole } from '../contract';

// The Active Users page of authenticationui (System Administration → Active Users, authenticationui/admin/activeUsers.page): who is logged in, and since
// authenticationui 1.5.0 / authentication 2.6.0 (HAI-1330, AUT-38), each login's session location: the login location, or the one the user last changed to.
//
// The page lists every login on the server, the ones of real people included. The tests only ever look at the rows of the throwaway users they create
// (found with the table's search box), never at the whole table, so that neither the assertions nor their failure messages carry anyone else's username.

const PAGE_URL = 'authenticationui/admin/activeUsers.page';
const COLUMNS = ['Username', 'IP Address', 'Login Date', 'Last Activity Date', 'Session Location'];

// A user created for the test and logged in, in a browser context of its own, at a session location.
interface LoggedInUser {
  user: TestUser;
  context: BrowserContext;
}

// A Login Location other than the run's session location, read from the server, so that two logins can be told apart.
const otherLoginLocation = async (api: APIRequestContext, notUuid: string): Promise<string> => {
  const res = await api.get('location?tag=Login%20Location&v=custom:(uuid)&limit=100');
  expect(res.ok(), `get login locations: ${res.status()}`).toBeTruthy();
  const other = ((await res.json()).results as { uuid: string }[]).find((l) => l.uuid !== notUuid);
  expect(other, 'the server needs at least two locations tagged "Login Location"').toBeTruthy();
  return other!.uuid;
};

// The row of one user in the table: the table's search box narrows the table to the username (the table shows 10 logins a page, and the others' rows are not in
// the page at all), then the row whose first cell is exactly that username.
const userRow = async (page: Page, username: string): Promise<Locator> => {
  // Typed key by key: the table filters on key events, which fill() does not send.
  const search = page.locator('#active-users-table_filter input');
  await search.clear();
  await search.pressSequentially(username);
  return page.locator('#active-users-table tbody tr').filter({ has: page.locator('td:first-child', { hasText: new RegExp(`^${username}$`) }) });
};

const sessionLocationCell = (row: Locator): Locator => row.locator('td').nth(4);

// A throwaway user, logged in at a session location in a browser context of its own (not the shared login, whose session location the other specs rely on).
// Each one is logged out after the test (so that its login leaves the list at once, not when the session expires) and retired.
const activeUsersTest = test.extend<{ logIn: (role: UserRole, locationUuid: string) => Promise<LoggedInUser> }>({
  logIn: async ({ api, playwright, browser, site }, use) => {
    const created: { user: TestUser; context?: BrowserContext }[] = [];
    await use(async (role, locationUuid) => {
      const entry: { user: TestUser; context?: BrowserContext } = { user: await createUserWithRole(api, role) };
      created.push(entry);
      entry.context = await newLoggedInContext(playwright, browser, site, entry.user, locationUuid);
      return entry as LoggedInUser;
    });
    for (const { user, context } of created) {
      if (context) {
        await context.request.delete(`${site.api.baseUrl}/ws/rest/v1/session`).catch(() => undefined);
        await context.close();
      }
      await cleanupUser(api, user);
    }
  },
});

activeUsersTest.describe('active-users', () => {
  activeUsersTest('is reached from System Administration and shows the columns, with the admin’s own session location', async ({ api, site, logIn }) => {
    const admin = await logIn('sysAdmin', site.sessionLocationUuid);
    const page = await admin.context.newPage();

    const dashboard = new AppDashboardPage(page);
    await dashboard.goto();
    await dashboard.open(APPS.systemAdministration);
    await page.locator(`a[href*="${PAGE_URL}"]`).click();
    await expect(page).toHaveURL(new RegExp(PAGE_URL.replace(/\./g, '\\.')));

    await expect(page.locator('#active-users-table thead th')).toHaveText(COLUMNS);
    const row = await userRow(page, admin.user.username);
    await expect(row).toHaveCount(1);
    await expect(sessionLocationCell(row)).toHaveText(await getLocationName(api, site.sessionLocationUuid));
  });

  activeUsersTest('shows another user at their own session location', async ({ api, site, logIn }) => {
    const otherLocationUuid = await otherLoginLocation(api, site.sessionLocationUuid);
    const admin = await logIn('sysAdmin', site.sessionLocationUuid);
    const physician = await logIn('physician', otherLocationUuid);

    const page = await admin.context.newPage();
    await page.goto(PAGE_URL);
    const row = await userRow(page, physician.user.username);
    await expect(row).toHaveCount(1);
    await expect(sessionLocationCell(row)).toHaveText(await getLocationName(api, otherLocationUuid));
  });

  activeUsersTest('shows the location a user changed to, not the login location', async ({ api, site, logIn }) => {
    const otherLocationUuid = await otherLoginLocation(api, site.sessionLocationUuid);
    const admin = await logIn('sysAdmin', site.sessionLocationUuid);
    const physician = await logIn('physician', site.sessionLocationUuid);

    const page = await admin.context.newPage();
    await page.goto(PAGE_URL);
    let row = await userRow(page, physician.user.username);
    await expect(sessionLocationCell(row)).toHaveText(await getLocationName(api, site.sessionLocationUuid));

    // The physician changes location (what the header's location menu does): the session location of the login is recorded after each request.
    const changed = await physician.context.request.post(`${site.api.baseUrl}/ws/rest/v1/session`, { data: { sessionLocation: otherLocationUuid } });
    expect(changed.ok(), `change session location: ${changed.status()}`).toBeTruthy();

    await page.reload();
    row = await userRow(page, physician.user.username);
    await expect(row).toHaveCount(1);
    await expect(sessionLocationCell(row)).toHaveText(await getLocationName(api, otherLocationUuid));
  });
});
