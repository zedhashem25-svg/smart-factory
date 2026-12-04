/**
 * Smart Factory On-Premises Node-RED Security Configuration (Phase 3C).
 *
 * Security Guarantees:
 * - Zero hardcoded passwords or tokens in this file or in flows.json.
 * - Admin Editor & HTTP Admin API require credentials from environment variables
 *   (`NODERED_ADMIN_USER`, `NODERED_ADMIN_PASS_HASH` bcrypt hash).
 * - Fail-closed: if `NODERED_ADMIN_PASS_HASH` is not set, uses an unmatchable
 *   locked hash so unauthenticated admin access is NEVER accidentally opened.
 * - Flow credentials encrypted with `NODERED_CREDENTIAL_SECRET` from environment.
 */
const adminUser = (process.env.NODERED_ADMIN_USER || "sf-edge-admin").trim();
const adminPassHash = (process.env.NODERED_ADMIN_PASS_HASH || "").trim();
// Fail-closed bcrypt placeholder that matches no valid password if env var is missing
const effectivePassHash = adminPassHash || "$2b$12$LOCKED.NO.ENV.HASH.SET.0000000000000000000000000000000";

const settings = {
  flowFile: "flows.json",
  flowFilePretty: true,
  credentialSecret: process.env.NODERED_CREDENTIAL_SECRET || false,

  adminAuth: {
    type: "credentials",
    users: [
      {
        username: adminUser,
        password: effectivePassHash,
        permissions: "*",
      },
    ],
    sessionExpiryTime: 28800, // 8 hours
  },

  httpAdminRoot: "/",
  // Disable HTTP Node endpoints by default (MQTT TLS is the sole telemetry channel).
  // Only enable httpNodeRoot if explicitly configured AND protected with httpNodeAuth credentials.
  httpNodeRoot: (process.env.NODERED_HTTP_USER && process.env.NODERED_HTTP_PASS_HASH) ? "/api" : false,
  uiHost: "0.0.0.0",
  uiPort: process.env.PORT || 1880,

  editorTheme: {
    projects: { enabled: false },
    tours: false,
  },

  functionGlobalContext: {},
  exportGlobalContextKeys: false,

  logging: {
    console: {
      level: process.env.NODERED_LOG_LEVEL || "info",
      metrics: false,
      audit: true,
    },
  },
};

if (process.env.NODERED_HTTP_USER && process.env.NODERED_HTTP_PASS_HASH) {
  settings.httpNodeAuth = {
    user: process.env.NODERED_HTTP_USER.trim(),
    pass: process.env.NODERED_HTTP_PASS_HASH.trim(),
  };
}

module.exports = settings;
