import { type Page, expect } from '@playwright/test';

// The login page (login.htm): username, then password, then the location list. A user with a secret question (the Manage Accounts app sets it up) is also asked
// for the answer after the password; the user who accepted the terms and conditions is not asked for them (createUserWithRole does that).
export class LoginPage {
  constructor(readonly page: Page) {}

  async goto(): Promise<void> {
    await this.page.goto('login.htm');
  }

  // Logs in and picks the location. `secretAnswer` is the answer to the user's secret question, when the user has one. `facility` is for a server that
  // lists its facilities (visit locations) before the locations, as ZL's does for a user who may use more than one: it is picked first.
  async logIn(username: string, password: string, location: string, secretAnswer?: string, facility?: string): Promise<void> {
    await this.page.locator('#username').fill(username);
    await this.page.locator('#password').fill(password);
    await this.page.locator('#login-button').click();
    if (secretAnswer !== undefined) {
      await this.page.locator('#answer').fill(secretAnswer);
      await this.page.locator('#login-button').click();
    }
    // A user who has not accepted the terms and conditions is sent to them first (the throwaway users that createUserWithRole makes have accepted them)
    const terms = this.page.locator('#termsAcceptCheckbox-field');
    await terms.or(this.page.locator('ul.visit-location-select li, li.location-list-item')).first().waitFor();
    if (await terms.isVisible()) {
      await terms.click();
      await this.page.locator('#save-button').click();
    }
    if (facility !== undefined) {
      await this.page.locator('ul.visit-location-select li', { hasText: facility }).first().click();
    }
    await this.page.locator('li.location-list-item', { hasText: location }).first().click();
    await expect(this.page).not.toHaveURL(/login\.htm/);
  }

  async logOut(): Promise<void> {
    await this.page.goto('appui/header/logout.action?successUrl=openmrs');
  }
}
