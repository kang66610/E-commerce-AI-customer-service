export type TicketStatus = 'pending' | 'in_progress' | 'waiting_customer' | 'resolved'
export type TicketPriority = 'normal' | 'high'
export type TicketKind = 'general' | 'after_sale' | 'logistics'
export type TicketBlock = { type: 'ticket'; ticket_no: string; kind: TicketKind; status: TicketStatus }
export type TicketEvent = { id: string; type: string; new_status: TicketStatus | null; created_at: string }
export type TicketMessage = { id: string; role: 'customer' | 'assistant' | 'staff'; text: string; created_at: string; attachment_id?: string | null }
export type ReturnCase = {
  id: string; status: 'requested' | 'approved' | 'rejected' | 'return_shipped' | 'inspected'
    | 'refund_approved' | 'refund_pending' | 'refund_failed' | 'refunded' | 'replacement_shipped' | 'exchanged';
  service_kind: 'return' | 'exchange'; replacement_tracking_no: string | null;
  label: string; version: number; tracking_no: string | null; amount_cents: number | null;
  refund_reference?: string | null; updated_at: string;
}
export type Ticket = {
  last_customer_at?: string
  context?: {
    customer: string; category: string | null; paid_cents: number | null
    items: {name:string; quantity:number}[]
    preferences: Record<string, string | number>
    history: {number:string; kind:TicketKind; status:TicketStatus; updated:string}[]
  } | null
  ticket_no: string; kind: TicketKind; status: TicketStatus; version: number; created_at: string; updated_at: string;
  summary: string; conversation_id?: string; resolution?: string | null; resolved_at?: string | null;
  order_no?: string | null; assignee_id?: string | null; assignee_name?: string | null;
  item_name?: string | null; item_sku?: string | null; waiting_reason?: string | null;
  return_case?: ReturnCase | null;
  priority: TicketPriority; first_response_due_at: string; first_response_at: string | null; overdue: boolean;
  handoff?: { order_no: string | null; order_status: string | null; next_step: string; return_check?: string; tracking_status?: string; tracking_updated_at?: string | null };
  evidence?: { article_key: string; title: string; version_no: number }[];
  events?: TicketEvent[]; messages?: TicketMessage[];
}
export const ticketKinds: Record<TicketKind, string> = { general: '人工咨询', after_sale: '售后申请', logistics: '物流咨询' }
export const ticketPriorities: Record<TicketPriority, string> = { normal: '普通', high: '优先' }
export const ticketStatuses: Record<TicketStatus, string> = { pending: '待受理', in_progress: '处理中', waiting_customer: '等待顾客补充', resolved: '已结案' }
