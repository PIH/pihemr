import { type Locator, type Page, expect } from '@playwright/test';
import { closeTwoFactorPrompt } from './two-factor-prompt';

// The home page (index.htm) of the legacy UI: one button per app that the user's roles and the session location offer. The app ids are the ones of
// pihcore's CustomAppLoaderConstants.Apps. Opening the dashboard first and clicking an app is what a user does; the form specs skip it by opening the form by URL.
export const APPS = {
  activeVisits: 'mirebalaisreports.activeVisitsList',
  archivesRoom: 'paperrecord.app.archivesRoom',
  awaitingAdmission: 'coreapps.app.awaitingAdmission',
  checkIn: 'mirebalais.liveCheckin',
  inpatients: 'mirebalaisreports.inpatients',
  legacyAdmin: 'pih.app.admin.legacyAdmin',
  myAccount: 'emr.myAccount',
  patientRegistration: 'registrationapp.registerPatient',
  reports: 'reportingui.reports',
  systemAdministration: 'coreapps.app.systemAdministration',
  // "Capture Vitals" (the Selenium suite's UHM_VITALS, pih.uhm.app.vitals, is not an app of the current server)
  captureVitals: 'pih.app.vitalsSearch',
} as const;

export type AppId = (typeof APPS)[keyof typeof APPS];

export class AppDashboardPage {
  constructor(readonly page: Page) {
    void closeTwoFactorPrompt(page);
  }

  async goto(): Promise<void> {
    await this.page.goto('index.htm');
  }

  // The button of an app: a link to the app entry router with the app id (the page has no ids on them).
  appLink(appId: string): Locator {
    return this.page.locator(`a[href$="appEntryRouter.page?app=${appId}"]`);
  }

  async open(appId: string): Promise<void> {
    await this.appLink(appId).click();
  }

  // What the user sees offered. `present` is true when the button is there, false when it is not (the roles do not grant the app). The first app that is
  // expected is awaited, so that the check that follows does not run before the page has rendered its buttons.
  async expectApps(present: string[], absent: string[]): Promise<void> {
    for (const appId of present) {
      await expect(this.appLink(appId), `app ${appId} should be offered`).toBeVisible();
    }
    for (const appId of absent) {
      await expect(this.appLink(appId), `app ${appId} should not be offered`).toHaveCount(0);
    }
  }
}
