/**
 * A button's label wraps where its box is narrower than 13rem of the text's
 * size, as on a phone with large text. The box takes `@container`, and must
 * hold nothing that is `fixed`: some browsers confine that to a container.
 */
export const NARROW_BUTTON =
  "@max-[13rem]:h-auto @max-[13rem]:min-w-0 @max-[13rem]:gap-1 @max-[13rem]:px-1! @max-[13rem]:whitespace-normal @max-[13rem]:wrap-anywhere";
