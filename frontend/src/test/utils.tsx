import { ThemeProvider } from "@mui/material";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";

import { AuthProvider } from "../app/AuthProvider";
import { AppRoutes } from "../app/routes";
import { theme } from "../app/theme";

function newClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function providers(children: ReactElement, route: string, client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <ThemeProvider theme={theme}>
        <MemoryRouter initialEntries={[route]}>
          <AuthProvider>{children}</AuthProvider>
        </MemoryRouter>
      </ThemeProvider>
    </QueryClientProvider>
  );
}

// `queryClient` lets a test wait until a response has been processed (isFetching() === 0)
// before asserting that something is absent.
export function renderApp(route = "/") {
  const queryClient = newClient();
  return Object.assign(render(providers(<AppRoutes />, route, queryClient)), { queryClient });
}

export function renderWithProviders(ui: ReactElement, route = "/") {
  const queryClient = newClient();
  return Object.assign(render(providers(ui, route, queryClient)), { queryClient });
}
