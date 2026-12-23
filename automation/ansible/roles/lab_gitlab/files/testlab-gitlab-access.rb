# frozen_string_literal: true

# =============================================================================
# testlab-gitlab-access — the administrator account and a short-lived token
# =============================================================================
# Run by the lab automation (roles/lab_gitlab) with:  gitlab-rails runner <file>
#
#   - names the built-in administrator LAB_ADMIN_USERNAME and gives it
#     LAB_ADMIN_PASSWORD (skipped when they are not set)
#   - makes an access token for this run, which expires tomorrow and replaces
#     the one from any earlier run
#
# Prints one line of JSON: { "changed": [...], "token": "..." }.
# =============================================================================

require 'json'

TOKEN_NAME = 'testlab-automation'

admin = User.admins.order(:id).first || abort('This GitLab has no administrator.')
changed = []

username = ENV['LAB_ADMIN_USERNAME'].to_s
if username != '' && admin.username != username
  result = Users::UpdateService.new(admin, user: admin, username: username, name: username).execute
  abort("Could not rename the administrator: #{result[:message]}") unless result[:status] == :success
  changed << 'username'
end

password = ENV['LAB_ADMIN_PASSWORD'].to_s
if password != '' && !admin.reload.valid_password?(password)
  admin.password = admin.password_confirmation = password
  admin.password_automatically_set = false
  admin.password_expires_at = nil
  abort("Could not set the administrator's password: #{admin.errors.full_messages.join(', ')}") unless admin.save
  changed << 'password'
end

admin.personal_access_tokens.active.where(name: TOKEN_NAME).find_each(&:revoke!)
token = admin.personal_access_tokens.create!(name: TOKEN_NAME, scopes: %w[api], expires_at: Date.current + 1)

puts JSON.generate(changed: changed, token: token.token)
