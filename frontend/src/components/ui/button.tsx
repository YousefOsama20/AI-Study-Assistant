import { Slot } from "radix-ui"
import { cva, type VariantProps } from "class-variance-authority"
import type { ComponentProps } from "react"
import { cn } from "@/lib/utils"

const buttonVariants = cva("inline-flex items-center justify-center gap-2 rounded-md border font-semibold transition-colors disabled:opacity-50 disabled:pointer-events-none", {
  variants: {
    variant: { default: "bg-primary text-primary-foreground border-primary", outline: "bg-background border-border", ghost: "border-transparent", danger: "text-destructive border-border" },
    size: { default: "px-3 py-1.5", sm: "px-2 py-1 text-xs", icon: "size-8" },
  },
  defaultVariants: { variant: "outline", size: "default" },
})

export function Button({ className, variant, size, asChild, ...props }: ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Component = asChild ? Slot.Root : "button"
  return <Component {...props} className={cn(buttonVariants({ variant, size }), className)} />
}
