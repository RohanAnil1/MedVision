import { forwardRef, type ButtonHTMLAttributes } from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

const variants = cva('btn', {
  variants: {
    variant: { default: 'btn-lit', secondary: 'btn-quiet', ghost: 'btn-ghost', mark: 'btn-mark' },
    size: { default: 'btn-text', small: 'btn-small', icon: 'btn-icon' },
  },
  defaultVariants: { variant: 'secondary', size: 'default' },
})
export const Button = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof variants>>(
  ({className, variant, size, type = 'button', ...props}, ref) => <button ref={ref} type={type} className={twMerge(clsx(variants({variant, size}), className))} {...props}/>)
Button.displayName = 'Button'
