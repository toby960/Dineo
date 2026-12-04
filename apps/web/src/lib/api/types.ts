/**
 * Named aliases for generated OpenAPI types (src/lib/api/schema.d.ts — regenerate with
 * `pnpm gen:api`, or `pnpm gen:api:file` while /api/v1/openapi.json is broken).
 */
import type { components } from "./schema";

type S = components["schemas"];

export type MeOut = S["MeOut"];
export type LocationOut = S["LocationOut"];
export type UserOut = S["UserOut"];
export type UserCreate = S["UserCreate"];
export type UserUpdate = S["UserUpdate"];
export type Role = S["Role"];
export type MembershipIn = S["MembershipIn"];

export type SettingsOut = S["SettingsOut"];
export type LocationSettings = S["LocationSettingsData-Output"];
export type LocationSettingsInput = S["LocationSettingsData-Input"];
export type TaxRate = S["TaxRate-Output"];

export type CategoryOut = S["CategoryOut"];
export type ItemOut = S["ItemOut"];
export type ItemIn = S["ItemIn"];
export type ItemPatch = S["ItemPatch"];
export type GroupOut = S["GroupOut"];
export type OptionOut = S["OptionOut"];
export type DraftOut = S["DraftOut"];
export type VersionSummaryOut = S["VersionSummaryOut"];
export type CustomerMenuOut = S["CustomerMenuOut"];
export type CustomerCategoryOut = S["CustomerCategoryOut"];
export type CustomerItemOut = S["CustomerItemOut"];
export type CustomerGroupOut = S["CustomerGroupOut"];
export type CustomerOptionOut = S["CustomerOptionOut"];

export type TableOut = S["TableOut"];
export type QrOut = S["QrOut"];
export type SessionOpenedOut = S["SessionOpenedOut"];
export type CustomerSessionOut = S["CustomerSessionOut"];
export type AssistanceReason = S["AssistanceIn"]["reason"];
export type AssistanceOut = S["AssistanceOut"];

export type StationOut = S["StationOut"];
export type StationList = S["StationList"];
export type TicketOut = S["TicketOut"];
export type TicketItemOut = S["TicketItemOut"];
export type TicketSnapshot = S["TicketSnapshot"];

export type TaskOut = S["TaskOut"];
export type TaskList = S["TaskList"];
export type TaskDetail = S["TaskDetail"];

export type PaymentCreatedOut = S["PaymentCreatedOut"];
export type CustomerPaymentOut = S["CustomerPaymentOut"];
export type PaymentOut = S["PaymentOut"];
export type PaymentPage = S["PaymentPage"];
export type PaymentDetailOut = S["PaymentDetailOut"];
export type RefundOut = S["RefundOut"];
export type ReconciliationOut = S["ReconciliationOut"];
export type FakeCheckoutOut = S["FakeCheckoutOut"];
export type FakeCompleteOut = S["FakeCompleteOut"];

export type StaffNotificationOut = S["StaffNotificationOut"];
export type NotificationPage = S["Page_StaffNotificationOut_"];
export type CustomerNotificationsOut = S["CustomerNotificationsOut"];

export type SalesReport = S["SalesReport"];
export type ItemsReport = S["ItemsReport"];
export type ServiceTimesReport = S["ServiceTimesReport"];
export type PaymentsReport = S["PaymentsReport"];
export type Durations = S["Durations"];

// ordering
export type OrderOut = S["OrderOut"];
export type OrderItemOut = S["OrderItemOut"];
export type OrderPage = S["OrderPage"];
export type StaffOrderOut = S["StaffOrderOut"];
export type CustomerOrderOut = S["CustomerOrderOut"];
export type CustomerOrderList = S["CustomerOrderList"];
export type OrderSubmitIn = S["SubmitOrderIn"];
export type StaffOrderSubmitIn = S["StaffSubmitOrderIn"];
export type OrderItemIn = S["CartLineIn"];
export type OrderStatus = OrderOut["status"];

/** Entry of `error.details` for 409 ORDER_ITEM_UNAVAILABLE. */
export interface UnavailableDetail {
  menu_item_id?: string;
  modifier_option_id?: string;
  reason?: string;
}

// billing
export type BillOut = S["BillOut"];
export type CustomerBillOut = S["CustomerBillOut"];
export type BillLineOut = S["BillLineOut"];
export type BillPage = S["BillPage"];
export type SplitOut = S["SplitOut"];
export type AllocationOut = S["AllocationOut"];
export type TableHistoryOut = S["modules__tables__api__schemas__HistoryOut"];
