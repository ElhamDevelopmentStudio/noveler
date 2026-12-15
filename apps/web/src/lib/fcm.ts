import { registerFcmToken, unregisterFcmToken } from "@/services/jobs";

const FCM_TOKEN_STORAGE_KEY = "novelova_fcm_token";
const BROWSER_NOTIF_PREF_KEY = "novelova_browser_notifications_enabled";

export interface FirebaseWebConfig {
  apiKey: string;
  authDomain: string;
  projectId: string;
  storageBucket: string;
  messagingSenderId: string;
  appId: string;
  vapidKey: string;
}

export function getFirebaseWebConfig(): FirebaseWebConfig | null {
  const apiKey = import.meta.env.VITE_FIREBASE_API_KEY;
  const authDomain = import.meta.env.VITE_FIREBASE_AUTH_DOMAIN;
  const projectId = import.meta.env.VITE_FIREBASE_PROJECT_ID;
  const storageBucket = import.meta.env.VITE_FIREBASE_STORAGE_BUCKET;
  const messagingSenderId = import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID;
  const appId = import.meta.env.VITE_FIREBASE_APP_ID;
  const vapidKey = import.meta.env.VITE_FIREBASE_VAPID_KEY;

  if (!apiKey || !projectId || !messagingSenderId || !appId || !vapidKey) {
    return null;
  }

  return {
    apiKey,
    authDomain: authDomain || `${projectId}.firebaseapp.com`,
    projectId,
    storageBucket: storageBucket || `${projectId}.appspot.com`,
    messagingSenderId,
    appId,
    vapidKey,
  };
}

export function isNotificationsSupported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

export function isNotificationsEnabled(): boolean {
  if (!isNotificationsSupported()) return false;
  if (Notification.permission !== "granted") return false;
  return localStorage.getItem(BROWSER_NOTIF_PREF_KEY) !== "false";
}

export function showLocalBrowserNotification(
  title: string,
  body: string,
  clickUrl?: string,
): void {
  if (!isNotificationsEnabled()) return;
  if (typeof document !== "undefined" && document.visibilityState === "visible") {
    // User is actively viewing the tab (sonner toast already shows)
    return;
  }
  try {
    const notif = new Notification(title, {
      body,
      icon: "/favicon.ico",
    });
    if (clickUrl) {
      notif.onclick = () => {
        window.focus();
        window.location.href = clickUrl;
        notif.close();
      };
    }
  } catch {
    // Ignore browser notification errors
  }
}

async function loadFirebaseCompatScripts(): Promise<void> {
  const w = window as unknown as { firebase?: { apps?: unknown[]; initializeApp?: Function; messaging?: Function } };
  if (w.firebase && typeof w.firebase.messaging === "function") return;

  const loadScript = (src: string) =>
    new Promise<void>((resolve, reject) => {
      if (document.querySelector(`script[src="${src}"]`)) {
        resolve();
        return;
      }
      const script = document.createElement("script");
      script.src = src;
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => reject(new Error(`Failed to load ${src}`));
      document.head.appendChild(script);
    });

  await loadScript("https://www.gstatic.com/firebasejs/10.14.1/firebase-app-compat.js");
  await loadScript("https://www.gstatic.com/firebasejs/10.14.1/firebase-messaging-compat.js");
}

export async function enablePushNotifications(): Promise<{
  enabled: boolean;
  mode: "fcm" | "browser" | "denied";
  message: string;
}> {
  if (!isNotificationsSupported()) {
    return {
      enabled: false,
      mode: "denied",
      message: "Browser notifications are not supported in this browser.",
    };
  }

  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    localStorage.setItem(BROWSER_NOTIF_PREF_KEY, "false");
    return {
      enabled: false,
      mode: "denied",
      message: "Notification permission was denied by the browser.",
    };
  }

  localStorage.setItem(BROWSER_NOTIF_PREF_KEY, "true");

  const config = getFirebaseWebConfig();
  if (!config || !("serviceWorker" in navigator)) {
    return {
      enabled: true,
      mode: "browser",
      message:
        "Browser notifications enabled (configure VITE_FIREBASE_* & FCM_* in .env for background push).",
    };
  }

  try {
    const registration = await navigator.serviceWorker.register("/firebase-messaging-sw.js");
    await loadFirebaseCompatScripts();

    const w = window as unknown as {
      firebase: {
        apps: unknown[];
        initializeApp: (cfg: Record<string, string>) => void;
        messaging: () => {
          getToken: (opts: {
            vapidKey: string;
            serviceWorkerRegistration: ServiceWorkerRegistration;
          }) => Promise<string | null>;
        };
      };
    };

    if (!w.firebase.apps.length) {
      w.firebase.initializeApp({
        apiKey: config.apiKey,
        authDomain: config.authDomain,
        projectId: config.projectId,
        storageBucket: config.storageBucket,
        messagingSenderId: config.messagingSenderId,
        appId: config.appId,
      });
    }

    const messaging = w.firebase.messaging();
    const token = await messaging.getToken({
      vapidKey: config.vapidKey,
      serviceWorkerRegistration: registration,
    });

    if (token) {
      await registerFcmToken(token, navigator.platform || "Web Browser");
      localStorage.setItem(FCM_TOKEN_STORAGE_KEY, token);
      return {
        enabled: true,
        mode: "fcm",
        message: "FCM push notifications enabled for this device.",
      };
    }

    return {
      enabled: true,
      mode: "browser",
      message: "Browser notifications enabled (FCM token unavailable).",
    };
  } catch (err) {
    console.warn("FCM registration fell back to browser notifications:", err);
    return {
      enabled: true,
      mode: "browser",
      message: "Browser notifications enabled (FCM fallback active).",
    };
  }
}

export async function disablePushNotifications(): Promise<void> {
  localStorage.setItem(BROWSER_NOTIF_PREF_KEY, "false");
  const existingToken = localStorage.getItem(FCM_TOKEN_STORAGE_KEY);
  if (existingToken) {
    try {
      await unregisterFcmToken(existingToken);
    } catch {
      // Ignore network errors when unregistering
    }
    localStorage.removeItem(FCM_TOKEN_STORAGE_KEY);
  }
}
