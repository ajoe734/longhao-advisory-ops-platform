// UI-01..UI-34 -> the container that loads the module data and renders its feature components.
import type { Screen } from "./common";
import { SubscriptionApplicationsScreen, SubscriptionApplicationScreen } from "./subscriptions";
import { AuditEvidenceWorkspace } from "./audit";
import { ComplianceScreen } from "./compliance";
import {
  AmlCaseScreen, AmlQueueScreen, ContractScreen, Customer360Screen,
  CustomerSearchScreen, EntitlementsScreen, KycScreen,
} from "./onboarding";
import { SuitabilityMatchingScreen } from "./suitabilityMatching";
import {
  CandidateDetailScreen, CandidateQueueScreen, DeliveriesScreen, PublicationScreen, ReportVersionsScreen,
  ReviewQueueScreen, ReviewWorkspaceScreen, SignScreen,
} from "./research";
import { PortfolioCatalogScreen } from "./catalog";
import {
  AccessScreen, CommissionEntryScreen, CompanyPoolScreen,
  FunnelScreen, OpportunityScreen, OperationsScreen, OwnershipTransfersScreen, WorklistScreen,
} from "./operations";
import {
  FinanceCloseScreen, FinanceCommissionsScreen, FinanceExpenditureScreen, FinanceReconciliationScreen, FinanceRefundScreen,
  FinanceRevenueScreen,
} from "./finance";

import { ServiceWorkspaceCaseScreen, ServiceWorkspaceQueueScreen } from "./serviceWorkspace";

export type { Screen, ScreenProps } from "./common";

export const SCREENS: Record<string, Screen> = {
  "UI-01": CustomerSearchScreen,
  "UI-02": Customer360Screen,
  "UI-03": SubscriptionApplicationsScreen,
  "UI-04": SubscriptionApplicationScreen,
  "UI-05": ContractScreen,
  "UI-06": EntitlementsScreen,
  "UI-07": KycScreen,
  "UI-08": SuitabilityMatchingScreen,
  "UI-09": AmlQueueScreen,
  "UI-10": AmlCaseScreen,
  "UI-11": CandidateQueueScreen,
  "UI-12": CandidateDetailScreen,
  "UI-13": ReviewQueueScreen,
  "UI-14": ReviewWorkspaceScreen,
  "UI-15": ReportVersionsScreen,
  "UI-16": SignScreen,
  "UI-17": PublicationScreen,
  "UI-18": DeliveriesScreen,
  "UI-19": WorklistScreen,
  "UI-20": OpportunityScreen,
  "UI-21": FunnelScreen,
  "UI-22": CompanyPoolScreen,
  "UI-23": OwnershipTransfersScreen,
  "UI-24": FinanceCommissionsScreen,
  "UI-25": CommissionEntryScreen,
  "UI-26": ServiceWorkspaceQueueScreen,
  "UI-27": ServiceWorkspaceCaseScreen,
  "UI-28": FinanceReconciliationScreen,
  "UI-29": FinanceRefundScreen,
  "UI-30": FinanceRevenueScreen,
  "UI-31": FinanceCloseScreen,
  "UI-32": AuditEvidenceWorkspace,
  "UI-33": AccessScreen,
  "UI-34": OperationsScreen,
  "UX4-02": PortfolioCatalogScreen,
  "UX4-15": FinanceRefundScreen,
  "UX4-17": ComplianceScreen,
  "UX4-18": FinanceExpenditureScreen,
};
