import securities from '../../../data/reference/securities.json' with { type: 'json' };
import { createQuoteHandler } from '../../lib/quote-handler.js';

const quoteHandler = createQuoteHandler({ securities });

export async function onRequestGet(context) {
  return quoteHandler(context.request, context.env);
}
