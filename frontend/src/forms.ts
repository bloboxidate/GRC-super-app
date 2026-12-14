import type { ComponentType } from "react";
import FirewallForm from "./components/FirewallForm";

// Add a form component here when a new request type is added in the backend.
export const FORMS: Record<string, ComponentType> = {
  firewall_access: FirewallForm,
};
