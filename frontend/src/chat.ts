import type { Page } from './workspace'
import type { TicketBlock } from './tickets'

export type Conversation = { conversation_id: string; title: string; created_at: string; last_message_at: string | null }
export type Turn = {
  turn_id: string; status: 'queued' | 'running' | 'completed' | 'failed';
  user_message_id: string; assistant_message_id: string | null; error_code: string | null;
}
export type ConversationDetail = Conversation & { active_turn_id: string | null; latest_turn: Turn | null }
export type ProductBlock = { type: 'product'; sku: string; name: string; category: string; price_cents: number; in_stock: boolean }
export type TrackingBlock = {
  type: 'tracking'; order_no: string; status: string; carrier: string; tracking_no: string;
  last_location: string | null; last_event_at: string | null; eta_at: string | null;
  source: string; synced_at: string;
}
export type Citation = { article_key: string; title: string; version_no: number; effective_from: string | null }
export type TraceNode = { node: string; label: string; status: string; elapsed_ms: number }
export type AgentTrace = {
  intents?: string[]; router?: 'model' | 'rules' | 'fallback'; router_ms?: number; nodes?: TraceNode[];
  deferred?: string[]; evidence_count?: number; block_types?: string[]; action?: string | null;
  ticket_no?: string | null; elapsed_ms?: number; attempt?: number;
}
export type ChatMessage = {
  id: string; seq: number; turn_id: string | null; ticket_id: string | null; attachment_id: string | null; role: 'customer' | 'assistant' | 'staff';
  text: string; created_at: string; payload: { blocks?: (ProductBlock | TrackingBlock | TicketBlock)[]; citations?: Citation[]; trace?: AgentTrace };
}
export type MessagePage = { items: ChatMessage[]; next_after_seq: number; has_more: boolean }
export type ConversationPage = Page<Conversation>
export type QueuedMessage = { conversationId: string; client_message_id: string; text: string; attachment_id?: string }
