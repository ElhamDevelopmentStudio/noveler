import { lazy, Suspense } from "react";
import type { RouteObject } from "react-router-dom";
import { Navigate, useLocation } from "react-router-dom";
import { Layout } from "../components/layout";
import { GlobalLoading } from "../components/ui/global-loading";
import { useAuth } from "../context/auth-context";

const MaintenancePage = lazy(() =>
  import("../pages/(system)/maintenance").then((m) => ({ default: m.MaintenancePage })),
);
const NotFoundPage = lazy(() =>
  import("../pages/(system)/not-found").then((m) => ({ default: m.NotFoundPage })),
);
const LauncherPage = lazy(() =>
  import("../pages/(main)/launcher").then((m) => ({ default: m.LauncherPage })),
);
const ProfilePage = lazy(() =>
  import("../pages/(main)/profile").then((m) => ({ default: m.ProfilePage })),
);
const ProjectsPage = lazy(() =>
  import("../pages/(main)/projects").then((m) => ({ default: m.ProjectsPage })),
);
const CreateProjectPage = lazy(() =>
  import("../pages/(main)/create-project").then((m) => ({ default: m.CreateProjectPage })),
);
const ProjectWorkspacePage = lazy(() =>
  import("../pages/(main)/project-workspace").then((m) => ({ default: m.ProjectWorkspacePage })),
);
const StudioPage = lazy(() =>
  import("../pages/(main)/studio").then((m) => ({ default: m.StudioPage })),
);
const ArenaPage = lazy(() =>
  import("../pages/(main)/arena").then((m) => ({ default: m.ArenaPage })),
);
const VoiceCreationPage = lazy(() =>
  import("../pages/(main)/voice-creation").then((m) => ({ default: m.VoiceCreationPage })),
);
const SoundEffectsPage = lazy(() =>
  import("../pages/(main)/sound-effects").then((m) => ({ default: m.SoundEffectsPage })),
);
const SpeechToTextPage = lazy(() =>
  import("../pages/(main)/speech-to-text").then((m) => ({ default: m.SpeechToTextPage })),
);
const PronunciationLabPage = lazy(() =>
  import("../pages/(main)/pronunciation-lab").then((m) => ({ default: m.PronunciationLabPage })),
);

function LazyRoute({ children }: { children: React.ReactNode }) {
  return <Suspense fallback={<GlobalLoading />}>{children}</Suspense>;
}

function RootRedirect() {
  const { isAuthenticated, isLoading } = useAuth();
  if (isLoading) {
    return <GlobalLoading />;
  }
  if (isAuthenticated) {
    return (
      <LazyRoute>
        <LauncherPage />
      </LazyRoute>
    );
  }
  return <Navigate to="/login" replace />;
}

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading } = useAuth();
  const location = useLocation();
  if (isLoading) {
    return <GlobalLoading />;
  }
  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }
  return <LazyRoute>{children}</LazyRoute>;
}

export const mainRoutes: RouteObject[] = [
  {
    path: "/maintenance",
    element: (
      <LazyRoute>
        <MaintenancePage />
      </LazyRoute>
    ),
  },
  {
    path: "/",
    element: <RootRedirect />,
  },
  {
    path: "/launcher",
    element: (
      <ProtectedRoute>
        <LauncherPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/projects",
    element: (
      <ProtectedRoute>
        <ProjectsPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/projects/card",
    element: <Navigate to="/projects?view=card" replace />,
  },
  {
    path: "/projects/table",
    element: <Navigate to="/projects?view=table" replace />,
  },
  {
    path: "/projects/new",
    element: (
      <ProtectedRoute>
        <CreateProjectPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/projects/create",
    element: <Navigate to="/projects/new" replace />,
  },
  {
    path: "/projects/:projectId",
    element: (
      <ProtectedRoute>
        <ProjectWorkspacePage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/studio",
    element: (
      <ProtectedRoute>
        <StudioPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/studio/:projectId",
    element: (
      <ProtectedRoute>
        <StudioPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/studio/:projectId/:chapterId",
    element: (
      <ProtectedRoute>
        <StudioPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/arena",
    element: (
      <ProtectedRoute>
        <ArenaPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/arena/:sessionId",
    element: (
      <ProtectedRoute>
        <ArenaPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/voice-creation",
    element: (
      <ProtectedRoute>
        <VoiceCreationPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/sound-effects",
    element: (
      <ProtectedRoute>
        <SoundEffectsPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/speech-to-text",
    element: (
      <ProtectedRoute>
        <SpeechToTextPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/speech-to-text/:jobId",
    element: (
      <ProtectedRoute>
        <SpeechToTextPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/pronunciation-lab",
    element: (
      <ProtectedRoute>
        <PronunciationLabPage />
      </ProtectedRoute>
    ),
  },
  {
    path: "/profile",
    element: (
      <ProtectedRoute>
        <ProfilePage />
      </ProtectedRoute>
    ),
  },
  {
    element: <Layout />,
    children: [
      {
        path: "*",
        element: (
          <LazyRoute>
            <NotFoundPage />
          </LazyRoute>
        ),
      },
    ],
  },
];
