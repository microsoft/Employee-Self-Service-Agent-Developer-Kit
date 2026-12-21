import { useEffect, useRef, useState } from 'react';
import type { ReactWebChatProps } from 'botframework-webchat-component';
import {
  AdaptiveCard, CardElementContainer, Carousel, Container, HostConfig, Image, Media, OpenUrlAction,
  type CardElement,
  SerializationContext, ShowCardAction, ToggleVisibilityAction, Versions
} from 'adaptivecards';
import 'adaptivecards/lib/adaptivecards.css';
import { ADAPTIVE_CARD_CONTENT_TYPE, adaptiveCardSchema, isInlineCardImage, safeCardLink } from '../shared/adaptive-cards';
import { renderCardMarkdown } from './markdown';

AdaptiveCard.onProcessMarkdown = (text, result) => {
  result.outputHtml = renderCardMarkdown(text);
  result.didProcess = true;
};

function AdaptiveCardView({ content }: { content: unknown }) {
  const host = useRef<HTMLDivElement>(null);
  const [notices, setNotices] = useState<string[]>([]);
  const [failure, setFailure] = useState('');
  const [fallback, setFallback] = useState('');

  useEffect(() => {
    const target = host.current;
    if (!target) return;
    target.replaceChildren();
    setNotices([]);
    setFailure('');
    setFallback('');
    const parsed = adaptiveCardSchema.safeParse(content);
    if (!parsed.success) {
      console.warn('[adaptive-card] invalid_payload');
      setFailure('This card is invalid.');
      return;
    }
    setFallback(parsed.data.fallbackText ?? '');
    const card = new AdaptiveCard();
    const renderedCards = new Set<HTMLElement>();
    const warnings = new Set<string>();
    const context = new SerializationContext();
    const disableInputs = () => {
      for (const input of card.getAllInputs()) {
        const element = input.renderedElement;
        if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ||
            element instanceof HTMLSelectElement || element instanceof HTMLButtonElement) element.disabled = true;
        element?.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | HTMLButtonElement>(
          'input, textarea, select, button'
        ).forEach(control => { control.disabled = true; });
      }
    };
    const openLink = (value: string | null | undefined) => {
      const url = safeCardLink(value);
      if (url) window.open(url, '_blank', 'noopener,noreferrer');
      else setNotices(previous => [...new Set([...previous, 'This link is not supported.'])]);
    };
    context.onParseAction = action => {
      if (action.iconUrl && !isInlineCardImage(action.iconUrl)) {
        action.iconUrl = undefined;
        warnings.add('External images are not loaded.');
      }
      if (action instanceof OpenUrlAction) {
        action.url = safeCardLink(action.url);
        if (!action.url) {
          action.isEnabled = false;
          warnings.add('Only HTTPS links can be opened.');
        }
      } else if (action instanceof ShowCardAction) {
        prepareElement(action.card);
      } else if (!(action instanceof ToggleVisibilityAction)) {
        action.isEnabled = false;
        action.tooltip = 'This chat cannot submit card actions.';
        warnings.add('Form submissions and server actions are not supported.');
      }
    };
    function prepareElement(element: CardElement) {
      if (element instanceof Image && element.url && !isInlineCardImage(element.url)) {
        element.url = undefined;
        element.isVisible = false;
        warnings.add('External images are not loaded.');
      }
      if (element instanceof Container && element.backgroundImage.url && !isInlineCardImage(element.backgroundImage.url)) {
        element.backgroundImage.url = undefined;
        warnings.add('External images are not loaded.');
      }
      if (element instanceof Media) {
        element.sources = [];
        element.captionSources = [];
        element.poster = undefined;
        element.isVisible = false;
        warnings.add('Embedded media is not supported.');
      }
      if (element instanceof Carousel) element.timer = undefined;
      if (element instanceof AdaptiveCard) {
        if (element.refresh || element.authentication) warnings.add('Card refresh and sign-in actions are not supported.');
        element.refresh = undefined;
        element.authentication = undefined;
      }
      if (element instanceof CardElementContainer) {
        for (let index = 0; index < element.getItemCount(); index++) prepareElement(element.getItemAt(index));
      }
    }
    card.hostConfig = new HostConfig({
      fontFamily: '"Segoe UI", system-ui, sans-serif',
      fontSizes: { small: 12, default: 14, medium: 16, large: 20, extraLarge: 24 },
      containerStyles: { default: { foregroundColors: { default: { default: '#202b43', subtle: '#5d6b83' } } } }
    });
    card.onExecuteAction = action => {
      if (action instanceof OpenUrlAction && action.isEnabled) openLink(action.url);
      else if (!(action instanceof ShowCardAction) && !(action instanceof ToggleVisibilityAction)) {
        setNotices(previous => [...new Set([...previous, 'This chat cannot submit card actions.'])]);
      }
    };
    card.onAnchorClicked = (_element, anchor) => { openLink(anchor.getAttribute('href')); return true; };
    card.onInlineCardExpanded = action => {
      if (action.card.renderedElement) renderedCards.add(action.card.renderedElement);
      disableInputs();
    };
    try {
      card.parse(parsed.data, context);
      prepareElement(card);
      if (card.version.compareTo(Versions.latest) > 0) {
        setFailure(`Card version ${parsed.data.version} is not supported.`);
      } else {
        const element = card.render();
        if (!element || (!element.textContent?.trim() && !element.querySelector('img, input, textarea, select'))) {
          throw new Error('Card did not produce visible content');
        }
        renderedCards.add(element);
        target.append(element);
        disableInputs();
        if (card.getAllInputs().length) warnings.add('Form submissions and server actions are not supported.');
        if (context.eventCount || card.validateProperties().validationEvents.length) {
          warnings.add('Some card content is not supported.');
        }
        setNotices([...warnings]);
      }
    } catch {
      console.warn('[adaptive-card] render_failed');
      target.replaceChildren();
      setFailure('This card could not be displayed.');
    }
    return () => {
      // The SDK's Carousel does not dispose its Swiper through releaseDOMResources.
      for (const root of renderedCards) {
        for (const element of root.querySelectorAll('.swiper-initialized')) {
          if ('swiper' in element && typeof element.swiper === 'object' && element.swiper !== null &&
              'destroy' in element.swiper && typeof element.swiper.destroy === 'function') {
            element.swiper.destroy(true, true);
          }
        }
      }
      card.releaseDOMResources();
      renderedCards.clear();
      target.replaceChildren();
    };
  }, [content]);

  return (
    <div className="adaptive-card" role="group" aria-label="Adaptive Card">
      <div ref={host} className="adaptive-card-content" />
      {failure && <div className="adaptive-card-notice" role="alert">
        <p>{failure}</p>
        {fallback && <div dangerouslySetInnerHTML={{ __html: renderCardMarkdown(fallback) }} />}
      </div>}
      {notices.length > 0 && <p className="adaptive-card-notice" role="status">{notices.join(' ')}</p>}
    </div>
  );
}

export const adaptiveCardAttachmentMiddleware: ReactWebChatProps['attachmentMiddleware'] = [
  () => next => props => props?.attachment.contentType === ADAPTIVE_CARD_CONTENT_TYPE
    ? <AdaptiveCardView content={props.attachment.content} />
    : next(props)
];
