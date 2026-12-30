require "json"

module Recovery
  def self.store(bundle)
    data = IO.popen(["/usr/bin/python3", "-IB", File.join(__dir__, "recovery.py")], &:read)
    raise "Cannot load App Store declarations" unless $?.success?
    JSON.parse(data).each do |id, (name, guard)|
      bundle.mas name, id: Integer(id) unless guard && File.directory?(guard)
    end
  end
end
