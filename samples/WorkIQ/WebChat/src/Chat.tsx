import ReactWebChat, { type ReactWebChatProps } from 'botframework-webchat-component';
import { adaptiveCardAttachmentMiddleware } from './AdaptiveCardView';
import { renderMarkdown, sanitizeHtml } from './markdown';
import type { WorkiqChatAdapter } from './workiq-chat-adapter';

type ChatProps = {
  adapter: WorkiqChatAdapter;
  disabled: boolean;
};

const htmlContentTransformMiddleware: ReactWebChatProps['htmlContentTransformMiddleware'] = [
  () => () => ({ documentFragment }) => sanitizeHtml(documentFragment)
];

const styleOptions: ReactWebChatProps['styleOptions'] = {
  accent: '#284cdd',
  backgroundColor: 'transparent',
  primaryFont: '"Segoe UI", system-ui, sans-serif',
  fontSizeSmall: '12px',
  paddingRegular: 14,
  paddingWide: 20,
  botAvatarInitials: 'AI',
  botAvatarBackgroundColor: '#e7edff',
  userAvatarInitials: '',
  avatarSize: 30,
  avatarBorderRadius: '10px',
  bubbleBackground: '#f1f4fa',
  bubbleBorderColor: '#f1f4fa',
  bubbleBorderRadius: 14,
  bubbleBorderWidth: 0,
  bubbleNubSize: 0,
  bubbleTextColor: '#202b43',
  bubbleFromUserBackground: '#e9eeff',
  bubbleFromUserBorderColor: '#e9eeff',
  bubbleFromUserBorderRadius: 14,
  bubbleFromUserBorderWidth: 0,
  bubbleFromUserNubSize: 0,
  bubbleFromUserTextColor: '#203880',
  bubbleMessageMaxWidth: 680,
  bubbleMessageMinWidth: 80,
  sendBoxBackground: '#ffffff',
  sendBoxBorderTop: '1px solid #e1e6ef',
  sendBoxHeight: 64,
  sendBoxTextColor: '#202b43',
  sendBoxPlaceholderColor: '#65718a',
  sendBoxDisabledTextColor: '#65718a',
  sendBoxButtonColor: '#284cdd',
  sendBoxButtonColorOnDisabled: '#8992a7',
  sendBoxTextWrap: true,
  sendBoxMaxHeight: 160,
  disableFileUpload: true,
  markdownRenderHTML: false,
  hideTelephoneKeypadButton: true,
  transcriptVisualKeyboardIndicatorColor: '#284cdd',
  transcriptActivityVisualKeyboardIndicatorColor: '#284cdd'
};

export default function Chat({ adapter, disabled }: ChatProps) {
  return (
    <div className="webchat-host" data-testid="webchat-host">
      <ReactWebChat
        key={adapter.key}
        directLine={adapter}
        userID={adapter.conversation?.userId ?? 'not-selected'}
        username="You"
        locale="en-US"
        disabled={disabled}
        sendTypingIndicator={false}
        styleOptions={styleOptions}
        renderMarkdown={renderMarkdown}
        htmlContentTransformMiddleware={htmlContentTransformMiddleware}
        attachmentMiddleware={adaptiveCardAttachmentMiddleware}
      />
    </div>
  );
}
