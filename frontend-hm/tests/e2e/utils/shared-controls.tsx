import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { PromptInputSubmit } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
} from "@/components/ui/input-group";
import { Select, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  Sidebar,
  SidebarGroup,
  SidebarGroupAction,
  SidebarGroupLabel,
  SidebarInput,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Toggle } from "@/components/ui/toggle";

export function sharedControlsMarkup() {
  return renderToStaticMarkup(
    <main className="m-3 flex flex-col items-start gap-2">
      {(["default", "sm", "lg", "icon", "icon-sm", "icon-lg"] as const).map(
        (size) => (
          <Button key={size} size={size} aria-label={`Button ${size}`}>
            {size.startsWith("icon") ? "•" : size}
          </Button>
        ),
      )}
      <Input aria-label="Input" />
      <PromptInputSubmit status="streaming" aria-label="Stop streaming" />
      <Select value="one">
        <SelectTrigger aria-label="Select default">
          <SelectValue placeholder="One" />
        </SelectTrigger>
      </Select>
      <Select value="one">
        <SelectTrigger size="sm" aria-label="Select small">
          <SelectValue placeholder="One" />
        </SelectTrigger>
      </Select>
      <Switch aria-label="Switch" />
      <Tabs defaultValue="one">
        <TabsList>
          <TabsTrigger value="one">Tab one</TabsTrigger>
          <TabsTrigger value="two">Tab two</TabsTrigger>
        </TabsList>
      </Tabs>
      {(["default", "sm", "lg"] as const).map((size) => (
        <Toggle key={size} aria-label={`Toggle ${size}`} size={size}>
          Toggle
        </Toggle>
      ))}
      <InputGroup>
        <InputGroupAddon align="block-end">
          {(["xs", "sm", "icon-xs", "icon-sm"] as const).map((size) => (
            <InputGroupButton
              key={size}
              aria-label={`Input group ${size}`}
              size={size}
            >
              •
            </InputGroupButton>
          ))}
        </InputGroupAddon>
      </InputGroup>
      <label className="flex items-center gap-2">
        <input type="checkbox" /> Checkbox
      </label>
      <label className="flex items-center gap-2">
        <input type="radio" /> Radio
      </label>
      <SidebarProvider>
        <Sidebar collapsible="none">
          <SidebarTrigger />
          <SidebarInput aria-label="Sidebar input" />
          <SidebarGroup>
            <SidebarGroupLabel>Group</SidebarGroupLabel>
            <SidebarGroupAction aria-label="Group action">•</SidebarGroupAction>
          </SidebarGroup>
          <SidebarMenu>
            {(["default", "sm", "lg"] as const).map((size) => (
              <SidebarMenuItem key={size}>
                <SidebarMenuButton size={size}>Entry {size}</SidebarMenuButton>
                <SidebarMenuAction aria-label={`Entry action ${size}`}>
                  •
                </SidebarMenuAction>
              </SidebarMenuItem>
            ))}
            <SidebarMenuItem>
              <SidebarMenuSub>
                <SidebarMenuSubItem>
                  <SidebarMenuSubButton href="#sub">
                    Sub-entry
                  </SidebarMenuSubButton>
                </SidebarMenuSubItem>
              </SidebarMenuSub>
            </SidebarMenuItem>
          </SidebarMenu>
        </Sidebar>
      </SidebarProvider>
    </main>,
  );
}
