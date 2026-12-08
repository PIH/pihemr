import { closeTwoFactorPrompt } from '../pages/two-factor-prompt';
import { type APIRequestContext, type Browser, type BrowserContext, type PlaywrightWorkerArgs, expect } from '@playwright/test';
import type { CreatePatientOptions, CreateUserOptions, SiteSettings, TestEncounter, TestPatient, TestUser, UserRole } from '../contract';

// The REST commands behind the fixtures: they create a synthetic patient with a visit (and an encounter) and void it all afterwards.
// What differs per site comes from `site` (see SiteSettings); there is no purge anywhere, so the harness user does not need the Purge privileges.

// "Clinic or Hospital Visit"
export const CLINIC_OR_HOSPITAL_VISIT_TYPE_UUID = 'f01c54cb-2225-471a-9cd5-d348552c337c';

// A new identifier for the site's patient identifier type, issued by the server's idgen identifier source. It fails when the server does not issue one
// (a wrong source uuid, an exhausted pool, a harness user without the privilege), so that the test says why it could not create a patient.
export const generatePatientIdentifier = async (api: APIRequestContext, site: SiteSettings): Promise<string> => {
  const res = await api.post(`idgen/identifiersource/${site.patientIdentifier.sourceUuid}/identifier`, { data: {} });
  expect(res.ok(), `generate a patient identifier from idgen source ${site.patientIdentifier.sourceUuid}: ${res.status()} ${await res.text()}`).toBeTruthy();
  return (await res.json()).identifier;
};

// Creates a synthetic patient. Names contain no digits.
export const createPatient = async (api: APIRequestContext, site: SiteSettings, opts: CreatePatientOptions = {}): Promise<TestPatient> => {
  const res = await api.post('patient', {
    data: {
      identifiers: [
        {
          identifier: await generatePatientIdentifier(api, site),
          identifierType: site.patientIdentifier.typeUuid,
          location: site.visitLocationUuid,
          preferred: true,
        },
      ],
      person: {
        gender: opts.gender ?? 'F',
        birthdate: opts.birthdate ?? '1990-01-01',
        birthdateEstimated: false,
        names: [{ givenName: opts.givenName ?? 'AutoE', familyName: opts.familyName ?? 'Tester', preferred: true }],
        addresses: [],
        attributes: [],
      },
    },
  });
  expect(res.ok(), `create patient: ${res.status()}`).toBeTruthy();
  return res.json();
};

// Every datetime the harness sends is 60 seconds in the past. The server rejects an encounter (and a visit start, and an obs)
// dated after its own clock ("Encounter.datetimeShouldBeBeforeCurrent", HTTP 400), and a developer machine's clock that leads the
// server's by even 200 ms made about one create in ten fail at random. Do not use a bare new Date() for these.

// Starts a visit for the patient. Entry forms (the ones that create the encounter) open inside a visit.
export const createVisit = async (api: APIRequestContext, site: SiteSettings, patientUuid: string): Promise<string> => {
  const res = await api.post('visit', {
    data: {
      patient: patientUuid,
      visitType: site.visitTypeUuid ?? CLINIC_OR_HOSPITAL_VISIT_TYPE_UUID,
      location: site.visitLocationUuid,
      startDatetime: new Date(Date.now() - 60_000).toISOString(),
    },
  });
  expect(res.ok(), `create visit: ${res.status()}`).toBeTruthy();
  return (await res.json()).uuid;
};

// Starts a visit for the patient and records an empty encounter of the given type in it, at the session location. The section
// forms are edit forms for an existing encounter, so the encounter has to exist before the form opens.
export const createVisitWithEncounter = async (
  api: APIRequestContext,
  site: SiteSettings,
  patientUuid: string,
  encounterTypeUuid: string,
): Promise<TestEncounter> => {
  const now = new Date(Date.now() - 60_000).toISOString();

  const visitRes = await api.post('visit', {
    data: {
      patient: patientUuid,
      visitType: site.visitTypeUuid ?? CLINIC_OR_HOSPITAL_VISIT_TYPE_UUID,
      location: site.visitLocationUuid,
      startDatetime: now,
    },
  });
  expect(visitRes.ok(), `create visit: ${visitRes.status()}`).toBeTruthy();
  const visit = await visitRes.json();

  const encRes = await api.post('encounter', {
    data: {
      patient: patientUuid,
      encounterType: encounterTypeUuid,
      location: site.sessionLocationUuid,
      encounterDatetime: now,
      visit: visit.uuid,
    },
  });
  expect(encRes.ok(), `create encounter: ${encRes.status()}`).toBeTruthy();
  const encounter = await encRes.json();

  return { uuid: encounter.uuid, visitUuid: visit.uuid };
};

// Voids what the test created for the patient: encounters (which voids their obs and orders), then visits.
// Saving a section form twice voids the first save's obs, so listing the encounters and visits is enough; there is no foreign key to work around.
export const voidClinicalDataForPatient = async (api: APIRequestContext, patientUuid: string): Promise<void> => {
  const encRes = await api.get(`encounter?patient=${patientUuid}&limit=100`);
  expect(encRes.ok()).toBeTruthy();
  for (const encounter of (await encRes.json()).results) {
    const res = await api.delete(`encounter/${encounter.uuid}`);
    expect(res.ok(), `void encounter ${encounter.uuid}: ${res.status()} ${await res.text()}`).toBeTruthy();
  }

  const visitRes = await api.get(`visit?patient=${patientUuid}&includeInactive=true&limit=100`);
  expect(visitRes.ok()).toBeTruthy();
  for (const visit of (await visitRes.json()).results) {
    const res = await api.delete(`visit/${visit.uuid}`);
    expect(res.ok(), `void visit ${visit.uuid}: ${res.status()} ${await res.text()}`).toBeTruthy();
  }
};

// Saving some section forms enrolls the patient in a program (e.g. section-ncd-followup enrolls in NCD).
// Enrollments are voided with the patient, so they stop counting in program reports.
export const voidProgramEnrollments = async (api: APIRequestContext, patientUuid: string): Promise<void> => {
  const res = await api.get(`programenrollment?patient=${patientUuid}&v=custom:(uuid)&limit=100`);
  expect(res.ok()).toBeTruthy();
  for (const enrollment of (await res.json()).results) {
    const del = await api.delete(`programenrollment/${enrollment.uuid}`);
    expect(del.ok(), `void enrollment: ${del.status()}`).toBeTruthy();
  }
};

// Voids the patient (DELETE without `purge=true`).
export const deletePatient = async (api: APIRequestContext, uuid: string): Promise<void> => {
  const res = await api.delete(`patient/${uuid}`);
  expect(res.ok(), `void patient: ${res.status()}`).toBeTruthy();
};

// Voids a synthetic patient with everything the test created: encounters (with their obs and orders), visits and
// program enrollments, then the patient. Nothing is purged, so the user does not need the Purge privileges; the voided
// patients keep their `Auto… Tester` name, so a name-filtered cleanup can still find them.
export const cleanupPatient = async (api: APIRequestContext, patientUuid: string): Promise<void> => {
  await voidClinicalDataForPatient(api, patientUuid);
  await voidProgramEnrollments(api, patientUuid);
  await deletePatient(api, patientUuid);
};

// Birthdate for a patient who is `years` old today. The date is two days before the birthday: the browser
// machine, the test runner and the server may be in different timezones, and a patient born exactly
// `years` ago would read as `years - 1` on a server whose date is a day behind.
export const birthdateYearsAgo = (years: number): string => {
  const d = new Date();
  d.setFullYear(d.getFullYear() - years);
  d.setDate(d.getDate() - 2);
  return d.toISOString().slice(0, 10);
};

// Birthdate for a patient who is `days` old today (a newborn: forms for age < 42 days). One day earlier, for the same timezone reason; `days` must be at least 1.
export const birthdateDaysAgo = (days: number): string => {
  const d = new Date();
  d.setDate(d.getDate() - days - 1);
  return d.toISOString().slice(0, 10);
};

// The application role (the "capability" the Manage Accounts app grants) and the provider role of each kind of user the smoke tests log in as.
// The provider role names are the ones of the providermanagement module's `providerrole` metadata.
const USER_ROLES: Record<UserRole, { applicationRole: string; providerRole: string }> = {
  physician: { applicationRole: 'Application Role: physician', providerRole: 'Physician' },
  pharmacyManager: { applicationRole: 'Application Role: pharmacyManager', providerRole: 'Pharmacist' },
  archivistClerk: { applicationRole: 'Application Role: archivistClerk', providerRole: 'Archivist/Clerk' },
  sysAdmin: { applicationRole: 'Application Role: sysAdmin', providerRole: 'Administrator' },
  scheduleManager: { applicationRole: 'Application Role: scheduleManager', providerRole: 'Administrator' },
};

// Meets OpenMRS's default password policy (8+ characters with an upper-case letter, a lower-case letter and a digit) and differs on every run, so no
// password is in the repo and a user left behind by a crashed run cannot be logged in as with a known password.
const generatePassword = (): string => `Aa1${Math.random().toString(36).slice(2, 10)}${Math.random().toString(36).slice(2, 6).toUpperCase()}`;

// Creates a synthetic user with the application role of `role`, and a provider with the matching provider role, over REST (what the smoke tests inserted by
// SQL). The user can log in with the returned username and password, and has accepted the terms and conditions, so that no page stands between the login and
// the apps. The username is unique per run (retired users stay in the database). Undo it with cleanupUser.
export const createUserWithRole = async (api: APIRequestContext, role: UserRole, opts: CreateUserOptions = {}): Promise<TestUser> => {
  const { applicationRole, providerRole } = USER_ROLES[role];
  const username = opts.username ?? `autoe-${role.toLowerCase()}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;
  const password = opts.password ?? generatePassword();

  // Looked up first, so that a server without the role leaves no half-created user behind.
  // The REST user resource takes roles by uuid (a role's name is not accepted: the user would silently get none).
  const rolesRes = await api.get('role?v=custom:(uuid,name)&limit=500');
  expect(rolesRes.ok(), `get roles: ${rolesRes.status()}`).toBeTruthy();
  const roleUuids = (await rolesRes.json()).results as { uuid: string; name: string }[];
  const roleUuidOf = (name: string): string => {
    const found = roleUuids.find((r) => r.name === name);
    expect(found, `the server has no role "${name}"`).toBeTruthy();
    return found!.uuid;
  };
  const providerRoleRes = await api.get(`providerrole?v=custom:(uuid,name)&limit=100`);
  expect(providerRoleRes.ok(), `get provider role ${providerRole}: ${providerRoleRes.status()}`).toBeTruthy();
  const foundRole = ((await providerRoleRes.json()).results as { uuid: string; name: string }[]).find((r) => r.name === providerRole);
  expect(foundRole, `the server has no provider role "${providerRole}"`).toBeTruthy();

  const personRes = await api.post('person', {
    data: {
      gender: 'M',
      birthdate: '1980-01-01',
      names: [{ givenName: opts.givenName ?? 'AutoU', familyName: opts.familyName ?? 'Tester', preferred: true }],
    },
  });
  expect(personRes.ok(), `create person for user: ${personRes.status()} ${await personRes.text()}`).toBeTruthy();
  const personUuid: string = (await personRes.json()).uuid;

  const userProperties: Record<string, string> = {
    defaultLocale: opts.locale ?? 'en',
    termsAndConditionsAcceptedDate: '2005-01-01 00:00:00.0',
  };
  if (opts.forcePasswordChange) {
    userProperties.forcePassword = 'true';
  }
  const userRes = await api.post('user', {
    // systemId: without one the server generates it, and users created at the same moment (parallel workers) get the same one; a user whose systemId is shared
    // cannot be retired ("Username ... or system id ... is already in use").
    data: {
      username,
      systemId: username,
      password,
      person: personUuid,
      roles: [roleUuidOf(applicationRole), roleUuidOf('Privilege Level: Full')],
      userProperties,
    },
  });
  expect(userRes.ok(), `create user ${username}: ${userRes.status()} ${await userRes.text()}`).toBeTruthy();
  const userUuid: string = (await userRes.json()).uuid;

  const providerRes = await api.post('provider', {
    data: { person: personUuid, identifier: username, providerRole: foundRole!.uuid },
  });
  expect(providerRes.ok(), `create provider for ${username}: ${providerRes.status()} ${await providerRes.text()}`).toBeTruthy();

  return { uuid: userUuid, personUuid, providerUuid: (await providerRes.json()).uuid, username, password, role };
};

// Retires the user and its provider and voids its person. Nothing is purged: OpenMRS cannot purge a user that has changed their own password or that created
// data (TRUNK-5736), which is why the Selenium suite had to leave `createUserWithPhysicianRoleAndUserChangesOwnPassword` ignored.
// A user that the test created through the UI (Manage Accounts) is found by username.
export const cleanupUser = async (
  api: APIRequestContext,
  user: { username: string; uuid?: string; providerUuid?: string; personUuid?: string },
): Promise<void> => {
  let { uuid, personUuid, providerUuid } = user;
  if (!uuid || !personUuid) {
    const res = await api.get(`user?q=${encodeURIComponent(user.username)}&v=custom:(uuid,username,person:(uuid))`);
    expect(res.ok(), `find user ${user.username}: ${res.status()}`).toBeTruthy();
    const found = ((await res.json()).results as { uuid: string; username: string; person: { uuid: string } }[]).find((u) => u.username === user.username);
    if (!found) {
      return;
    }
    uuid = found.uuid;
    personUuid = found.person.uuid;
  }
  if (!providerUuid) {
    const res = await api.get(`provider?user=${uuid}&v=custom:(uuid)`);
    providerUuid = res.ok() ? ((await res.json()).results as { uuid: string }[])[0]?.uuid : undefined;
  }
  if (providerUuid) {
    const res = await api.delete(`provider/${providerUuid}?reason=e2e%20cleanup`);
    expect(res.ok(), `retire provider ${providerUuid}: ${res.status()} ${await res.text()}`).toBeTruthy();
  }
  const userRes = await api.delete(`user/${uuid}?reason=e2e%20cleanup`);
  expect(userRes.ok(), `retire user ${user.username}: ${userRes.status()} ${await userRes.text()}`).toBeTruthy();
  const personRes = await api.delete(`person/${personUuid}?reason=e2e%20cleanup`);
  expect(personRes.ok(), `void person of ${user.username}: ${personRes.status()} ${await personRes.text()}`).toBeTruthy();
};

// A browser context logged in as the given user at the given session location (the user's own login, not the shared one). The empty storage state matters:
// the test runner gives `playwright.request.newContext()` the config's `storageState` (the shared login), and the login below would then change the session
// location of the shared login, for every spec running in parallel. The caller closes the context.
export const newLoggedInContext = async (
  playwright: PlaywrightWorkerArgs['playwright'],
  browser: Browser,
  site: SiteSettings,
  credentials: { username: string; password: string },
  sessionLocationUuid: string = site.sessionLocationUuid,
): Promise<BrowserContext> => {
  const login = await playwright.request.newContext({ storageState: { cookies: [], origins: [] } });
  const token = Buffer.from(`${credentials.username}:${credentials.password}`).toString('base64');
  const res = await login.post(`${site.api.baseUrl}/ws/rest/v1/session`, {
    data: { locale: 'en', sessionLocation: sessionLocationUuid },
    headers: { 'Content-Type': 'application/json', Authorization: `Basic ${token}` },
    timeout: 60_000,
  });
  expect(res.ok(), `log in as ${credentials.username}: ${res.status()}`).toBeTruthy();
  const context = await browser.newContext({ storageState: await login.storageState() });
  await login.dispose();
  context.on('page', (page) => void closeTwoFactorPrompt(page));
  return context;
};
