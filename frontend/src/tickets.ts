export type TicketStatus = 'pending' | 'in_progress' | 'resolved'
export type TicketKind = 'general' | 'after_sale' | 'logistics'
export type TicketBlock = { type: 'ticket'; ticket_no: string; kind: TicketKind; status: TicketStatus }
export type TicketEvent = { id: string; type: string; new_status: TicketStatus | null; created_at: string }
export type TicketMessage = { id: string; role: 'customer' | 'assistant' | 'staff'; text: string; created_at: string }
export type Ticket = {
  ticket_no: string; kind: TicketKind; status: TicketStatus; version: number; created_at: string; updated_at: string;
  summary: string; conversation_id?: string; resolution?: string | null; resolved_at?: string | null;
  order_no?: string | null; assignee_id?: string | null; assignee_name?: string | null;
  evidence?: { article_key: string; title: string; version_no: number }[];
  events?: TicketEvent[]; messages?: TicketMessage[];
}
export const ticketKinds: Record<TicketKind, string> = { general: '人工咨询', after_sale: '售后申请', logistics: '物流咨询' }
export const ticketStatuses: Record<TicketStatus, string> = { pending: '待受理', in_progress: '处理中', resolved: '已结案' }
