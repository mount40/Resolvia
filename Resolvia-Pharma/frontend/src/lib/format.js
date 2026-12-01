/** Display helpers shared across the admin views. */

const DATE_TIME = new Intl.DateTimeFormat('en-GB', {
  dateStyle: 'medium',
  timeStyle: 'short'
});

const DATE_ONLY = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium' });

export function dateTime(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? '—' : DATE_TIME.format(parsed);
}

export function dateOnly(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? '—' : DATE_ONLY.format(parsed);
}

export function relative(value) {
  if (!value) return '';
  const diffMs = Date.now() - new Date(value).valueOf();
  const minutes = Math.round(diffMs / 60000);
  if (Math.abs(minutes) < 1) return 'just now';
  if (Math.abs(minutes) < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export const STATUS_LABELS = {
  received: 'Received',
  analyzing: 'Analyzing',
  analysis_failed: 'Analysis failed',
  awaiting_review: 'Awaiting review',
  changes_requested: 'Changes requested',
  routed_compliance: 'Routed to compliance',
  approved: 'Approved',
  sending: 'Sending',
  sent: 'Reply sent',
  send_failed: 'Send failed',
  closed: 'Closed'
};

export const STATUS_TONES = {
  received: 'neutral',
  analyzing: 'info',
  analysis_failed: 'crit',
  awaiting_review: 'brand',
  changes_requested: 'warn',
  routed_compliance: 'warn',
  approved: 'info',
  sending: 'info',
  sent: 'good',
  send_failed: 'crit',
  closed: 'neutral'
};

export const FLAG_LABELS = {
  data_protection: 'Data protection',
  adverse_event: 'Adverse event',
  falsified_suspected: 'Falsified medicine suspected',
  quality_defect: 'Quality defect',
  cold_chain_breach: 'Cold-chain breach',
  medical_advice_sought: 'Medical advice sought',
  vulnerable_customer: 'Vulnerable patient',
  legal_threat: 'Legal threat',
  repeat_complaint: 'Repeat complaint',
  media_or_regulator_mention: 'Regulator / media'
};

export const FLAG_TONES = {
  data_protection: 'crit',
  adverse_event: 'crit',
  falsified_suspected: 'crit',
  quality_defect: 'info',
  cold_chain_breach: 'warn',
  medical_advice_sought: 'warn',
  vulnerable_customer: 'warn',
  legal_threat: 'warn',
  repeat_complaint: 'neutral',
  media_or_regulator_mention: 'warn'
};

export const URGENCY_TONES = {
  breached: 'crit',
  critical: 'crit',
  warning: 'warn',
  good: 'good'
};

export const CHANNEL_LABELS = {
  web_form: 'Web form',
  email: 'Email',
  agent_console: 'Agent console'
};

export const ACTION_LABELS = {
  case_created: 'Case created',
  contact_consent_given: 'Contact consent given',
  acknowledgement_sent: 'Acknowledgement sent',
  analysis_completed: 'Analysis completed',
  analysis_failed: 'Analysis failed',
  draft_edited: 'Draft edited',
  draft_approved: 'Draft approved',
  reply_sent: 'Reply sent',
  reply_send_failed: 'Reply send failed',
  changes_requested: 'Changes requested',
  routed_to_compliance: 'Routed to compliance',
  case_assigned: 'Case assigned',
  case_closed: 'Case closed',
  policy_created: 'Policy created',
  policy_updated: 'Policy updated',
  policy_retired: 'Policy retired',
  policy_deleted: 'Policy deleted',
  inbound_poll: 'Inbound mail polled',
  inbound_email_processed: 'Inbound email processed',
  inbound_email_rejected: 'Inbound email rejected',
  user_signed_in: 'Signed in',
  user_signed_out: 'Signed out'
};

export const label = (map, key, fallback = '—') => map[key] ?? key ?? fallback;

export function severityTone(severity) {
  return { low: 'good', medium: 'warn', high: 'crit' }[severity] ?? 'neutral';
}

export function daysRemainingText(sla) {
  if (!sla) return '';
  const days = sla.daysRemaining;
  const basis = sla.dayBasis === 'business' ? 'business days' : 'days';
  if (days < 0) return `${Math.abs(days)} ${basis} overdue`;
  if (days === 0) return 'Due today';
  if (days === 1) return '1 day left';
  return `${days} ${basis} left`;
}
