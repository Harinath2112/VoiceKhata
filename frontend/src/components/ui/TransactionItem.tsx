import type { R3Transaction } from '../../types/r3';
import { useTranslation } from '../../hooks/useTranslation';
import { TxTypeBadge } from './StatusBadge';

export function TransactionItem({
  tx,
  showCustomerName = true,
  onSelectCustomer,
}: {
  tx: R3Transaction;
  showCustomerName?: boolean;
  onSelectCustomer?: (customerId: number) => void;
}) {
  const { t, formatCurrency, formatDateTime } = useTranslation();
  const isPayment = tx.tx_type === 'PAYMENT';

  return (
    <li className="flex items-start justify-between gap-3 py-3">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          {showCustomerName &&
            (onSelectCustomer ? (
              <button
                type="button"
                onClick={() => onSelectCustomer(tx.customer_id)}
                className="truncate text-sm font-bold text-[#0F172A] hover:text-[#059669]"
              >
                {tx.customer_name}
              </button>
            ) : (
              <span className="truncate text-sm font-bold text-[#0F172A]">
                {tx.customer_name}
              </span>
            ))}
          <TxTypeBadge txType={tx.tx_type} />
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[#475569]">
          <span>{formatDateTime(tx.created_at)}</span>
          <span>• {tx.source === 'VOICE' ? t('tx.voiceSource') : t('tx.manualSource')}</span>
          {tx.created_by_name && <span>• {t('tx.recordedBy', { name: tx.created_by_name })}</span>}
          {tx.note && <span className="truncate">• {tx.note}</span>}
        </div>
      </div>
      <div
        className={`shrink-0 text-right text-sm font-bold tabular-nums ${
          isPayment ? 'text-[#059669]' : 'text-amber-700'
        }`}
      >
        {isPayment ? '-' : '+'}
        {formatCurrency(tx.amount_paise)}
      </div>
    </li>
  );
}
